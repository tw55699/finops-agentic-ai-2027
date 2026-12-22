from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
from typing import Any

import yaml

from shared import llm_client

from .decimal_calculator import parse_exact_decimal
from .schemas import LlmTelemetry, TradeRecord
from .sqlite_ledger import SqliteLedger

_COST_SCALE = Decimal("0.000001")
_MILLION = Decimal("1000000")


def _coerce_yaml_rate(value: object, *, field_name: str) -> Decimal:
    """Parse YAML pricing rates into Decimal, stringifying YAML floats at the boundary."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean")
    if isinstance(value, float):
        return parse_exact_decimal(str(value), field_name=field_name)
    return parse_exact_decimal(value, field_name=field_name)


def _load_model_pricing_rates(
    config_path: str | Path,
    model_name: str,
) -> tuple[Decimal, Decimal] | None:
    """Load exact (input_per_1m, output_per_1m) rates for model_name from YAML."""
    path = Path(config_path)
    if not path.exists():
        return None

    try:
        raw_cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None

    pricing_map = raw_cfg.get("pricing_usd_per_1m_tokens")
    if not isinstance(pricing_map, dict):
        return None

    model_pricing = pricing_map.get(model_name)
    if not isinstance(model_pricing, dict):
        return None

    if "input" not in model_pricing or "output" not in model_pricing:
        return None

    input_rate = _coerce_yaml_rate(
        model_pricing["input"], field_name="input_cost_per_1m_usd"
    )
    output_rate = _coerce_yaml_rate(
        model_pricing["output"], field_name="output_cost_per_1m_usd"
    )
    return input_rate, output_rate


class AuditLogger:
    """High-level audit logger serializing trades and LLM telemetry into SqliteLedger."""

    def __init__(self, ledger: SqliteLedger | None = None) -> None:
        self.ledger = ledger if ledger is not None else SqliteLedger()

    def log_event(
        self,
        event_type: str,
        *,
        trade: TradeRecord | None = None,
        telemetry: LlmTelemetry | None = None,
        extra: dict[str, object] | None = None,
        created_at_utc: str | None = None,
    ) -> str:
        timestamp = (
            created_at_utc
            if created_at_utc is not None
            else datetime.now(timezone.utc).isoformat()
        )
        payload_dict: dict[str, object] = {}

        if trade is not None:
            payload_dict["trade"] = trade.model_dump(mode="json")
            if trade.idempotency_key:
                payload_dict["idempotency_key"] = trade.idempotency_key

        if telemetry is not None:
            telemetry_payload = telemetry.model_dump(mode="json")
            telemetry_payload["total_tokens"] = telemetry.total_tokens
            telemetry_payload["estimated_cost_usd"] = str(telemetry.estimated_cost_usd)
            payload_dict["telemetry"] = telemetry_payload

        if extra is not None:
            payload_dict["extra"] = extra

        payload_json = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"))
        return self.ledger.insert_entry(
            created_at_utc=timestamp,
            event_type=event_type,
            payload_json=payload_json,
        )

    def call_gemini_and_log(
        self,
        *,
        prompt: str,
        role: str = "fast_extract",
        config_path: str = "config/model_routing.yaml",
        client: Any | None = None,
        event_type: str = "LLM_CALL_TELEMETRY",
        extra: dict[str, object] | None = None,
        created_at_utc: str | None = None,
    ) -> tuple[str, LlmTelemetry, str]:
        """Call Gemini via call_gemini_resilient and persist telemetry into the ledger."""
        text, raw_telemetry = llm_client.call_gemini_resilient(
            prompt=prompt,
            role=role,
            config_path=config_path,
            client=client,
        )

        prompt_tokens = int(raw_telemetry["prompt_tokens"])
        output_tokens = int(raw_telemetry["output_tokens"])
        total_tokens = prompt_tokens + output_tokens
        model_used = str(raw_telemetry["model_used"])

        configured_rates = _load_model_pricing_rates(config_path, model_used)
        if configured_rates is not None:
            input_rate_per_1m, output_rate_per_1m = configured_rates
            pricing_source = "config_pricing_usd_per_1m_tokens"
        else:
            # Fallback only when YAML pricing for model_used is absent.
            estimated_cost = parse_exact_decimal(
                raw_telemetry["estimated_cost_usd"], field_name="estimated_cost_usd"
            )
            fallback_rate = (
                (estimated_cost * _MILLION) / Decimal(total_tokens)
                if total_tokens > 0 and estimated_cost > Decimal("0")
                else Decimal("0")
            )
            input_rate_per_1m = fallback_rate
            output_rate_per_1m = fallback_rate
            pricing_source = "blended_fallback"

        raw_latency = raw_telemetry["latency_ms"]
        latency_input = (
            str(raw_latency) if isinstance(raw_latency, float) else raw_latency
        )

        telemetry = LlmTelemetry(
            provider="gemini",
            model=model_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=output_tokens,
            input_cost_per_1m_usd=input_rate_per_1m,
            output_cost_per_1m_usd=output_rate_per_1m,
            latency_ms=parse_exact_decimal(
                latency_input, field_name="latency_ms"
            ),
        )

        input_cost_usd = (
            (Decimal(prompt_tokens) * input_rate_per_1m) / _MILLION
        ).quantize(_COST_SCALE, rounding=ROUND_HALF_UP)
        output_cost_usd = (
            (Decimal(output_tokens) * output_rate_per_1m) / _MILLION
        ).quantize(_COST_SCALE, rounding=ROUND_HALF_UP)

        merged_extra: dict[str, object] = {
            "role_requested": str(raw_telemetry["role_requested"]),
            "pricing_source": pricing_source,
            "input_cost_per_1m_usd": str(input_rate_per_1m),
            "output_cost_per_1m_usd": str(output_rate_per_1m),
            "input_cost_usd": str(input_cost_usd),
            "output_cost_usd": str(output_cost_usd),
            "raw_estimated_cost_usd": str(raw_telemetry["estimated_cost_usd"]),
        }
        if extra is not None:
            merged_extra.update(extra)

        entry_hash = self.log_event(
            event_type,
            telemetry=telemetry,
            extra=merged_extra,
            created_at_utc=created_at_utc,
        )
        return text, telemetry, entry_hash

    def verify_integrity(self) -> tuple[bool, str | None]:
        return self.ledger.verify_integrity()