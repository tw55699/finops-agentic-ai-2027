from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Any

from shared import llm_client

from .decimal_calculator import parse_exact_decimal
from .schemas import LlmTelemetry, TradeRecord
from .sqlite_ledger import SqliteLedger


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

        # Back-calculate per-1M rates from estimated_cost_usd so LlmTelemetry stays exact.
        prompt_tokens = int(raw_telemetry["prompt_tokens"])
        output_tokens = int(raw_telemetry["output_tokens"])
        total_tokens = prompt_tokens + output_tokens
        estimated_cost = parse_exact_decimal(
            raw_telemetry["estimated_cost_usd"], field_name="estimated_cost_usd"
        )

        if total_tokens > 0 and estimated_cost > Decimal("0"):
            effective_rate_per_1m: Decimal = (
                estimated_cost * Decimal("1000000")
            ) / Decimal(total_tokens)
        else:
            effective_rate_per_1m = Decimal("0")

        raw_latency = raw_telemetry["latency_ms"]
        latency_input = (
            str(raw_latency) if isinstance(raw_latency, float) else raw_latency
        )

        telemetry = LlmTelemetry(
            provider="gemini",
            model=str(raw_telemetry["model_used"]),
            prompt_tokens=prompt_tokens,
            completion_tokens=output_tokens,
            input_cost_per_1m_usd=effective_rate_per_1m,
            output_cost_per_1m_usd=effective_rate_per_1m,
            latency_ms=parse_exact_decimal(
                latency_input, field_name="latency_ms"
            ),
        )

        merged_extra: dict[str, object] = {
            "role_requested": str(raw_telemetry["role_requested"]),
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