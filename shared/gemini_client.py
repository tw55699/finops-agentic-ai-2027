from __future__ import annotations

import os
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from google import genai

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

ErrorKind = Literal["rate_limit", "transient", "client_error", "config_error", "unknown"]


@dataclass(frozen=True)
class GeminiTextResponse:
    model: str
    temperature: float
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    text: str
    error: str | None = None
    error_kind: ErrorKind | None = None
    attempts: int = 1


class RatePacer:
    """Enforces a minimum gap between calls so bursts stay under RPM limits."""

    def __init__(self, min_interval_sec: float = 0.0) -> None:
        self.min_interval_sec = max(0.0, min_interval_sec)
        self._last_call_monotonic: float | None = None

    def wait(self) -> None:
        if self.min_interval_sec <= 0.0:
            return
        now = time.monotonic()
        if self._last_call_monotonic is not None:
            elapsed = now - self._last_call_monotonic
            remaining = self.min_interval_sec - elapsed
            if remaining > 0:
                time.sleep(remaining)
        self._last_call_monotonic = time.monotonic()


def extract_retry_delay_sec(err_text: str) -> float | None:
    """Pulls retry delay (e.g. '33.7s' or 'retryDelay': '33s') from 429 text if present."""
    match = re.search(
        r"(?:retry in|retryDelay)\s*[:=']*\s*'?(\d+(?:\.\d+)?)s",
        err_text,
        re.IGNORECASE,
    )
    return float(match.group(1)) if match else None


def classify_gemini_error(err_text: str) -> ErrorKind:
    upper = err_text.upper()
    if (
        upper.startswith("CONFIG_ERROR:")
        or "MISSING GEMINI_API_KEY" in upper
        or "MISSING GOOGLE_API_KEY" in upper
    ):
        return "config_error"
    if "429" in upper or "RESOURCE_EXHAUSTED" in upper:
        return "rate_limit"
    if any(
        tok in upper
        for tok in ("500", "502", "503", "504", "UNAVAILABLE", "DEADLINE_EXCEEDED", "TIMEOUT")
    ):
        return "transient"
    if any(
        tok in upper
        for tok in ("400", "401", "403", "404", "INVALID_ARGUMENT", "PERMISSION_DENIED")
    ):
        return "client_error"
    return "unknown"


def _default_transport(
    prompt: str,
    system_instruction: str | None,
    model: str,
    temperature: float,
    response_mime_type: str | None,
    timeout_sec: float,
) -> tuple[str, int, int]:
    """Default google-genai SDK call returning (text, prompt_tokens, completion_tokens)."""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("CONFIG_ERROR: Missing GEMINI_API_KEY or GOOGLE_API_KEY environment variable")

    from google import genai  # type: ignore[import-not-found]
    from google.genai import types  # type: ignore[import-not-found]

    timeout_ms = max(10_000, int(timeout_sec * 1000)) if timeout_sec > 0 else 60_000
    client = genai.Client(api_key=api_key, http_options={"timeout": timeout_ms})
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        temperature=temperature,
        response_mime_type=response_mime_type,
    )
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=config,
    )
    usage = getattr(response, "usage_metadata", None)
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    completion_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    return (response.text or ""), prompt_tokens, completion_tokens


def call_gemini_resilient(
    prompt: str,
    *,
    system_instruction: str | None = None,
    model: str | None = None,
    temperature: float = 0.0,
    response_mime_type: str | None = None,
    timeout_sec: float = 60.0,
    pacer: RatePacer | None = None,
    max_retries: int = 3,
    base_backoff_sec: float = 8.0,
    max_retry_delay_sec: float = 60.0,
    transport_fn: Callable[..., tuple[str, int, int]] | None = None,
) -> GeminiTextResponse:
    """Calls Gemini with optional burst pacing and bounded exponential backoff on 429/5xx."""
    chosen_model = model or os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    invoke = transport_fn or _default_transport

    for attempt in range(max_retries + 1):
        if pacer is not None:
            pacer.wait()

        start = time.perf_counter()
        try:
            text, prompt_tokens, completion_tokens = invoke(
                prompt=prompt,
                system_instruction=system_instruction,
                model=chosen_model,
                temperature=temperature,
                response_mime_type=response_mime_type,
                timeout_sec=timeout_sec,
            )
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            return GeminiTextResponse(
                model=chosen_model,
                temperature=temperature,
                latency_ms=elapsed_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                text=text,
                attempts=attempt + 1,
            )
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            err_msg = str(exc)
            kind: ErrorKind = (
                "config_error"
                if isinstance(exc, ImportError) or err_msg.startswith("CONFIG_ERROR:")
                else classify_gemini_error(err_msg)
            )
            is_retryable = kind in ("rate_limit", "transient")
            if not is_retryable or attempt == max_retries:
                return GeminiTextResponse(
                    model=chosen_model,
                    temperature=temperature,
                    latency_ms=elapsed_ms,
                    prompt_tokens=0,
                    completion_tokens=0,
                    text="",
                    error=f"Gemini API error: {err_msg}",
                    error_kind=kind,
                    attempts=attempt + 1,
                )

            hinted_wait = extract_retry_delay_sec(err_msg)
            jitter = random.uniform(0.5, 2.0)
            base_wait = hinted_wait if hinted_wait is not None else base_backoff_sec * (2**attempt)
            sleep_for = min(base_wait, max_retry_delay_sec) + jitter
            time.sleep(sleep_for)

    raise AssertionError("Unreachable")