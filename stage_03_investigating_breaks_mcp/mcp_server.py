from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from .schemas import IntakeDecision, IntakeStatus

ALLOWED_INTAKE_TRANSITIONS = {"RECEIVED", "INVESTIGATING", "COMPLETED", "EXCEPTION"}

# SQLite authorizer codes
_SQLITE_OK = 0
_SQLITE_DENY = 1
_SQLITE_READ = 20
_SQLITE_SELECT = 21
_SQLITE_FUNCTION = 31


def _parse_decimal(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


class ReadOnlyLedgerMCPServer:
    """Guardrailed read-only MCP/query layer + narrow Stage 3 intake dedup store.

    Note: Investigation queries use a read-only SQLite connection (`mode=ro`,
    `PRAGMA query_only = ON`, authorizer). Intake deduplication uses a separate
    read-write connection strictly scoped to `stage3_intake_messages`; Stage 2's
    append-only `audit_ledger` is never modified by Stage 3.
    """

    def __init__(self, db_path: str | Path = "data/finops_ledger.db") -> None:
        self.db_path = Path(db_path).resolve()
        if not self.db_path.exists():
            raise FileNotFoundError(f"Ledger database not found: {self.db_path}")
        self._ensure_intake_schema()

    def _open_read_only(self) -> sqlite3.Connection:
        uri = f"{self.db_path.as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON;")

        def _authorizer(
            action_code: int,
            arg1: str | None,
            arg2: str | None,
            db_name: str | None,
            trigger_name: str | None,
        ) -> int:
            if action_code in (_SQLITE_READ, _SQLITE_SELECT, _SQLITE_FUNCTION):
                return _SQLITE_OK
            return _SQLITE_DENY

        conn.set_authorizer(_authorizer)
        return conn

    def _open_intake_rw(self) -> sqlite3.Connection:
        uri = f"{self.db_path.as_uri()}?mode=rw"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_intake_schema(self) -> None:
        with self._open_intake_rw() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stage3_intake_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    trade_id TEXT NOT NULL,
                    message_type TEXT NOT NULL,
                    source_system TEXT NOT NULL,
                    first_seen_utc TEXT NOT NULL,
                    last_seen_utc TEXT NOT NULL,
                    arrival_count INTEGER NOT NULL DEFAULT 1,
                    processing_status TEXT NOT NULL DEFAULT 'RECEIVED',
                    last_audit_entry_id INTEGER,
                    last_outcome_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_stage3_intake_trade_id
                    ON stage3_intake_messages (trade_id);
                """
            )
            conn.commit()

    @staticmethod
    def _evidence_id(query_name: str, payload: Any) -> str:
        canonical = json.dumps({"q": query_name, "data": payload}, sort_keys=True, default=str)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
        return f"ev_{query_name}_{digest}"

    @staticmethod
    def _compute_entry_hash(entry: dict[str, Any]) -> str:
        canonical = json.dumps(
            {
                "id": entry.get("id"),
                "created_at_utc": entry.get("created_at_utc"),
                "event_type": entry.get("event_type"),
                "payload_json": entry.get("payload_json"),
                "prev_hash": entry.get("prev_hash"),
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    # --- Predefined Read-Only Operations ---

    def get_positions_and_cash(self) -> dict[str, Any]:
        with self._open_read_only() as conn:
            tables = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "positions_and_cash" not in tables:
                rows: list[dict[str, Any]] = []
            else:
                rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM positions_and_cash ORDER BY id"
                    ).fetchall()
                ]
        payload = {"rows": rows, "count": len(rows)}
        return {"evidence_id": self._evidence_id("positions_and_cash", payload), **payload}

    def verify_audit_chain(self, limit: int = 1000) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 5000))
        with self._open_read_only() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, created_at_utc, event_type, prev_hash, entry_hash, payload_json
                    FROM audit_ledger
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            ]

        chain_valid = True
        mismatch_id: int | None = None
        reason: str | None = None
        expected_prev: str | None = None

        for row in rows:
            prev_hash = row.get("prev_hash")
            entry_hash = row.get("entry_hash")
            if expected_prev is not None and prev_hash != expected_prev:
                chain_valid = False
                mismatch_id = row.get("id")
                reason = f"prev_hash mismatch at entry id={mismatch_id}"
                break
            recomputed = self._compute_entry_hash(row)
            if entry_hash and len(str(entry_hash)) == 64 and entry_hash != recomputed:
                chain_valid = False
                mismatch_id = row.get("id")
                reason = f"entry_hash mismatch at entry id={mismatch_id}"
                break
            expected_prev = entry_hash

        payload = {
            "entries_checked": len(rows),
            "chain_valid": chain_valid,
            "mismatch_id": mismatch_id,
            "reason": reason,
        }
        return {"evidence_id": self._evidence_id("audit_chain_verify", payload), **payload}

    def get_audit_chain_status(self, limit: int = 100) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 1000))
        with self._open_read_only() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, created_at_utc, event_type, prev_hash, entry_hash, payload_json
                    FROM audit_ledger
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            ]
        chain_check = self.verify_audit_chain(limit=safe_limit)
        payload = {
            "entries": rows,
            "count": len(rows),
            "chain_valid": chain_check["chain_valid"],
            "chain_reason": chain_check["reason"],
            "chain_evidence_id": chain_check["evidence_id"],
        }
        return {"evidence_id": self._evidence_id("audit_chain_status", payload), **payload}

    def get_break_summary(self) -> dict[str, Any]:
        positions = self.get_positions_and_cash()["rows"]
        audit_status = self.get_audit_chain_status()
        audit_entries = audit_status["entries"]

        breaks: list[dict[str, Any]] = []
        for row in positions:
            if "expected_qty" in row or "expected_cash" in row:
                expected_qty = _parse_decimal(row.get("expected_qty"))
                observed_qty = _parse_decimal(row.get("observed_qty"))
                expected_cash = _parse_decimal(row.get("expected_cash"))
                observed_cash = _parse_decimal(row.get("observed_cash"))

                qty_variance = observed_qty - expected_qty
                cash_variance = observed_cash - expected_cash

                if qty_variance != Decimal("0") or cash_variance != Decimal("0"):
                    breaks.append(
                        {
                            **row,
                            "account": row.get("account_id"),
                            "instrument": row.get("asset_key"),
                            "qty_variance": str(qty_variance),
                            "cash_variance": str(cash_variance),
                            "has_qty_break": qty_variance != Decimal("0"),
                            "has_cash_break": cash_variance != Decimal("0"),
                        }
                    )
            else:
                cash_deficit = _parse_decimal(row.get("cash_deficit_usd"))
                share_break = _parse_decimal(row.get("unaccounted_shares"))
                if cash_deficit != Decimal("0") or share_break != Decimal("0"):
                    breaks.append(row)

        payload = {
            "position_breaks": breaks,
            "break_count": len(breaks),
            "audit_event_types": [e.get("event_type") for e in audit_entries],
            "audit_entry_count": len(audit_entries),
            "audit_chain_valid": audit_status["chain_valid"],
        }
        return {"evidence_id": self._evidence_id("break_summary", payload), **payload}

    def get_intake_record(self, idempotency_key: str) -> dict[str, Any]:
        with self._open_read_only() as conn:
            row = conn.execute(
                """
                SELECT id, idempotency_key, trade_id, message_type, source_system,
                       first_seen_utc, last_seen_utc, arrival_count, processing_status,
                       last_audit_entry_id, last_outcome_json
                FROM stage3_intake_messages
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
        record = dict(row) if row is not None else None
        payload = {"found": record is not None, "record": record}
        return {"evidence_id": self._evidence_id("intake_record", payload), **payload}

    # --- Narrow Stage 3 Intake Deduplication Guard (audit_ledger remains append-only) ---

    def record_intake_arrival(
        self,
        *,
        idempotency_key: str,
        trade_id: str,
        message_type: str,
        source_system: str,
        audit_entry_id: int | None = None,
        seen_at_utc: str | None = None,
        max_exception_retries: int = 2,
    ) -> IntakeDecision:
        now = seen_at_utc or datetime.now(timezone.utc).isoformat()
        with self._open_intake_rw() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO stage3_intake_messages (
                    idempotency_key, trade_id, message_type, source_system,
                    first_seen_utc, last_seen_utc, arrival_count, processing_status,
                    last_audit_entry_id
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 'RECEIVED', ?)
                """,
                (
                    idempotency_key,
                    trade_id,
                    message_type,
                    source_system,
                    now,
                    now,
                    audit_entry_id,
                ),
            )
            if cur.rowcount == 1:
                conn.commit()
                return IntakeDecision(
                    status=IntakeStatus.NEW_ARRIVAL,
                    idempotency_key=idempotency_key,
                    trade_id=trade_id,
                    arrival_count=1,
                    processing_status="RECEIVED",
                    first_seen_utc=now,
                    last_seen_utc=now,
                    last_audit_entry_id=audit_entry_id,
                    should_investigate=True,
                )

            conn.execute(
                """
                UPDATE stage3_intake_messages
                SET arrival_count = arrival_count + 1,
                    last_seen_utc = ?,
                    last_audit_entry_id = COALESCE(?, last_audit_entry_id)
                WHERE idempotency_key = ?
                """,
                (now, audit_entry_id, idempotency_key),
            )
            row = conn.execute(
                """
                SELECT idempotency_key, trade_id, arrival_count, processing_status,
                       first_seen_utc, last_seen_utc, last_audit_entry_id
                FROM stage3_intake_messages
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            conn.commit()

        arrival_count = int(row["arrival_count"])
        processing_status = str(row["processing_status"])
        allow_retry = (
            processing_status == "EXCEPTION"
            and arrival_count <= (1 + max_exception_retries)
        )

        return IntakeDecision(
            status=IntakeStatus.DUPLICATE_SUPPRESSED,
            idempotency_key=row["idempotency_key"],
            trade_id=row["trade_id"],
            arrival_count=arrival_count,
            processing_status=processing_status,
            first_seen_utc=row["first_seen_utc"],
            last_seen_utc=row["last_seen_utc"],
            last_audit_entry_id=row["last_audit_entry_id"],
            should_investigate=allow_retry,
        )

    def update_intake_outcome(
        self,
        *,
        idempotency_key: str,
        processing_status: str,
        outcome_json: str,
    ) -> None:
        if processing_status not in ALLOWED_INTAKE_TRANSITIONS:
            raise ValueError(f"Unsupported intake status: {processing_status}")
        with self._open_intake_rw() as conn:
            conn.execute(
                """
                UPDATE stage3_intake_messages
                SET processing_status = ?, last_outcome_json = ?
                WHERE idempotency_key = ?
                """,
                (processing_status, outcome_json, idempotency_key),
            )
            conn.commit()