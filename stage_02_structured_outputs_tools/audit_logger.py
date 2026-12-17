from __future__ import annotations

from datetime import datetime, timezone
import json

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

    def verify_integrity(self) -> tuple[bool, str | None]:
        return self.ledger.verify_integrity()