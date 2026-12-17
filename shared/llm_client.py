from __future__ import annotations

from decimal import Decimal
import time
from typing import Any

from google import genai
from google.genai import types

from shared.routing import load_routing_config

_LAST_CALL_BY_MODEL: dict[str, float] = {}


def _pace_model_call(model_name: str, spacing_map: dict[str, float]) -> None:
    min_gap = float(spacing_map.get(model_name, 0.0))
    if min_gap <= 0.0:
        return
    now = time.monotonic()
    last_call = _LAST_CALL_BY_MODEL.get(model_name)
    if last_call is not None:
        elapsed = now - last_call
        if elapsed < min_gap:
            time.sleep(min_gap - elapsed)
    _LAST_CALL_BY_MODEL[model_name] = time.monotonic()


def _estimate_cost_usd(
    model_name: str,
    prompt_tokens: int,
    output_tokens: int,
    pricing_map: dict[str, dict[str, float]],
) -> Decimal:
    rates = pricing_map.get(model_name, {})
    in_rate = Decimal(str(rates.get("input", 0.0)))
    out_rate = Decimal(str(rates.get("output", 0.0)))
    per_million = Decimal("1000000")
    input_cost = (Decimal(prompt_tokens) * in_rate) / per_million
    output_cost = (Decimal(output_tokens) * out_rate) / per_million
    return (input_cost + output_cost).quantize(Decimal("0.00000001"))


def call_gemini_resilient(
    prompt: str,
    role: str = "fast_extract",
    system_instruction: str | None = None,
    config_path: str = "config/model_routing.yaml",
    client: genai.Client | None = None,
) -> tuple[str, dict[str, Any]]:
    config = load_routing_config(config_path)
    roles_cfg = config.get("roles", {})
    if role not in roles_cfg:
        raise KeyError(f"Unknown routing role '{role}' in {config_path}")

    role_cfg = roles_cfg[role]
    guardrails = config.get("guardrails", {})
    spacing_map = guardrails.get("min_call_spacing_seconds", {})
    pricing_map = config.get("pricing_usd_per_1m_tokens", {})
    max_retries = int(guardrails.get("max_retries_per_model", 2))
    backoff_base = float(guardrails.get("retry_backoff_seconds", 1.5))

    candidates = [role_cfg["primary_model"], *role_cfg.get("fallbacks", [])]
    gemini_client = client or genai.Client()
    gen_config = types.GenerateContentConfig(
        temperature=float(role_cfg.get("temperature", 0.0)),
        max_output_tokens=int(role_cfg.get("max_output_tokens", 1024)),
        system_instruction=system_instruction,
        response_mime_type=role_cfg.get("response_mime_type"),
    )

    last_error: Exception | None = None
    for model_name in candidates:
        for attempt in range(max_retries + 1):
            start_ns = time.perf_counter_ns()
            try:
                _pace_model_call(model_name, spacing_map)
                response = gemini_client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=gen_config,
                )
                latency_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 2)
                usage = response.usage_metadata
                prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
                output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
                cost_usd = _estimate_cost_usd(
                    model_name, prompt_tokens, output_tokens, pricing_map
                )
                telemetry = {
                    "role_requested": role,
                    "model_used": model_name,
                    "prompt_tokens": prompt_tokens,
                    "output_tokens": output_tokens,
                    "latency_ms": latency_ms,
                    "estimated_cost_usd": str(cost_usd),
                }
                return (response.text or ""), telemetry
            except Exception as exc:
                last_error = exc
                if attempt < max_retries:
                    time.sleep(backoff_base * (2**attempt))

    raise RuntimeError(
        f"All candidate models failed for role '{role}' ({candidates}): {last_error}"
    )