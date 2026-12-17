from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3


class SqliteLedger:
    """Append-only SQLite ledger with SHA-256 hash chaining and DB-level immutability."""

    GENESIS_HASH = "0" * 64

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at_utc TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL UNIQUE
                )
                """
            )
            self.conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS prevent_audit_update
                BEFORE UPDATE ON audit_ledger
                BEGIN
                    SELECT RAISE(ABORT, 'audit_ledger is append-only: UPDATE forbidden');
                END;
                """
            )
            self.conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS prevent_audit_delete
                BEFORE DELETE ON audit_ledger
                BEGIN
                    SELECT RAISE(ABORT, 'audit_ledger is append-only: DELETE forbidden');
                END;
                """
            )

    def get_latest_hash(self) -> str:
        row = self.conn.execute(
            "SELECT entry_hash FROM audit_ledger ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["entry_hash"] if row is not None else self.GENESIS_HASH

    @staticmethod
    def compute_entry_hash(
        created_at_utc: str,
        event_type: str,
        payload_json: str,
        prev_hash: str,
    ) -> str:
        canonical = json.dumps(
            {
                "created_at_utc": created_at_utc,
                "event_type": event_type,
                "payload_json": payload_json,
                "prev_hash": prev_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def insert_entry(
        self,
        *,
        created_at_utc: str,
        event_type: str,
        payload_json: str,
    ) -> str:
        with self.conn:
            prev_hash = self.get_latest_hash()
            entry_hash = self.compute_entry_hash(
                created_at_utc, event_type, payload_json, prev_hash
            )
            self.conn.execute(
                """
                INSERT INTO audit_ledger (
                    created_at_utc, event_type, payload_json, prev_hash, entry_hash
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (created_at_utc, event_type, payload_json, prev_hash, entry_hash),
            )
        return entry_hash

    def verify_integrity(self) -> tuple[bool, str | None]:
        rows = self.conn.execute(
            """
            SELECT id, created_at_utc, event_type, payload_json, prev_hash, entry_hash
            FROM audit_ledger
            ORDER BY id ASC
            """
        ).fetchall()

        expected_prev = self.GENESIS_HASH
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return False, f"Broken prev_hash link at row id={row['id']}"
            recomputed = self.compute_entry_hash(
                row["created_at_utc"],
                row["event_type"],
                row["payload_json"],
                row["prev_hash"],
            )
            if recomputed != row["entry_hash"]:
                return False, f"Hash mismatch at row id={row['id']}"
            expected_prev = row["entry_hash"]

        return True, None