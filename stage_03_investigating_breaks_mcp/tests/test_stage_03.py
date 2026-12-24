from __future__ import annotations

from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import time

import pytest

from stage_03_investigating_breaks_mcp import (
    BoundedBreakInvestigator,
    IntakeStatus,
    InvestigationStatus,
    LoopConfig,
    ReadOnlyLedgerMCPServer,
    ReadOnlyToolRegistry,
)


def _stage2_hash(created_at_utc: str, event_type: str, payload_json: str, prev_hash: str) -> str:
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


def _make_seeded_db(tmp_path: Path, *, include_positions: bool = True) -> Path:
    db_path = tmp_path / "finops_ledger.db"

    try:
        from data.init_ledger import seed_morning_crisis_ledger

        ok, reason = seed_morning_crisis_ledger(db_path)
        assert ok, f"Stage 2 seed failed integrity check: {reason}"
        if not include_positions:
            conn = sqlite3.connect(db_path)
            conn.execute("DROP TABLE IF EXISTS positions_and_cash")
            conn.commit()
            conn.close()
        return db_path
    except ImportError:
        genesis = "0" * 64
        rows = [
            ("2026-12-17T05:30:00+00:00", "MORNING_INGEST_STARTED", '{"session":"05:30"}'),
            ("2026-12-17T05:30:05+00:00", "UNRECORDED_SETTLEMENT_PAYOUT", '{"trade_id":"SETT-0530-01"}'),
            ("2026-12-17T05:30:10+00:00", "ANOMALOUS_BORROW_FEE_DETECTED", '{"trade_id":"FEE-0530-01"}'),
        ]
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE audit_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at_utc TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            );
            """
        )
        prev = genesis
        for ts, ev, payload in rows:
            h = _stage2_hash(ts, ev, payload, prev)
            conn.execute(
                "INSERT INTO audit_ledger (created_at_utc, event_type, payload_json, prev_hash, entry_hash) VALUES (?, ?, ?, ?, ?)",
                (ts, ev, payload, prev, h),
            )
            prev = h
        if include_positions:
            conn.executescript(
                """
                CREATE TABLE positions_and_cash (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL,
                    asset_key TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    expected_qty TEXT NOT NULL,
                    observed_qty TEXT NOT NULL,
                    expected_cash TEXT NOT NULL,
                    observed_cash TEXT NOT NULL,
                    break_reason TEXT NOT NULL,
                    idempotency_key TEXT
                );
                INSERT INTO positions_and_cash (
                    account_id, asset_key, currency,
                    expected_qty, observed_qty,
                    expected_cash, observed_cash, break_reason, idempotency_key
                )
                VALUES (
                    'PB-PRIME-01', 'US88160R1014', 'USD',
                    '15000', '0',
                    '4200000.00', '0.00',
                    'Unrecorded settlement payout + prime broker borrowing fee anomaly',
                    'idem_sett_0530'
                );
                """
            )
        conn.commit()
        conn.close()
        return db_path


def test_real_schema_break_summary_and_two_separate_findings(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    summary = mcp.get_break_summary()
    assert summary["break_count"] == 1
    assert summary["parse_errors"] == []

    agent = BoundedBreakInvestigator(mcp, registry=registry)
    report = agent.run_investigation(idempotency_key="idem_sett_0530")
    assert report.status == InvestigationStatus.COMPLETED
    assert len(report.breaks) == 2

    by_id = {b.break_id: b for b in report.breaks}
    cash = by_id["BRK-CASH-001"]
    qty = by_id["BRK-QTY-002"]

    assert cash.expected_amount == Decimal("4200000.00")
    assert cash.actual_amount == Decimal("0.00")
    assert cash.variance == Decimal("-4200000.00")

    assert qty.expected_amount == Decimal("15000")
    assert qty.actual_amount == Decimal("0")
    assert qty.variance == Decimal("-15000")
    registry.close()


def test_verify_audit_chain_valid_on_seeded_db_and_detects_tamper(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)

    initial = mcp.verify_audit_chain()
    assert initial["entries_checked"] >= 3
    assert initial["chain_valid"] is True

    conn = sqlite3.connect(db_path)
    triggers = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_ledger'"
        )
    ]
    for trg in triggers:
        conn.execute(f"DROP TRIGGER IF EXISTS {trg}")
    conn.execute("UPDATE audit_ledger SET prev_hash = 'tampered' WHERE id = 2")
    conn.commit()
    conn.close()

    after_tamper = mcp.verify_audit_chain()
    assert after_tamper["chain_valid"] is False
    assert after_tamper["mismatch_id"] == 2


def test_planner_timeout_enforced_with_elapsed_bound(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    agent = BoundedBreakInvestigator(
        mcp,
        registry=registry,
        planner=lambda step, hist: (time.sleep(0.5), {"action": "finish", "breaks": []})[1],
        config=LoopConfig(max_steps=4, wall_clock_deadline_s=5.0, planner_timeout_s=0.03),
    )
    t0 = time.monotonic()
    report = agent.run_investigation(idempotency_key="idem_planner_timeout")
    elapsed = time.monotonic() - t0

    assert report.status == InvestigationStatus.TOOL_ERROR
    assert report.breaks == []
    assert elapsed < 0.25
    registry.close()


def test_evidence_validation_rejects_audit_only_evidence_and_bad_variance(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    def _planner(step: int, hist):
        if step == 1:
            return {"action": "tool", "tool_name": "get_break_summary", "args": {}}
        if step == 2:
            return {"action": "tool", "tool_name": "get_audit_chain_status", "args": {"limit": 10}}
        pos_ev = hist[0].evidence_id
        audit_ev = hist[1].evidence_id
        return {
            "action": "finish",
            "breaks": [
                {
                    "break_id": "BRK-AUDIT-ONLY",
                    "account": "PB-PRIME-01",
                    "instrument": "US88160R1014",
                    "expected_amount": "4200000.00",
                    "actual_amount": "0.00",
                    "variance": "-4200000.00",
                    "root_cause": "Cited audit evidence only",
                    "evidence_ids": [audit_ev],
                },
                {
                    "break_id": "BRK-BAD-VAR",
                    "account": "PB-PRIME-01",
                    "instrument": "US88160R1014",
                    "expected_amount": "4200000.00",
                    "actual_amount": "0.00",
                    "variance": "0.00",
                    "root_cause": "Wrong variance",
                    "evidence_ids": [pos_ev],
                },
            ],
            "summary": "Both should be rejected.",
        }

    agent = BoundedBreakInvestigator(mcp, registry=registry, planner=_planner)
    report = agent.run_investigation(idempotency_key="idem_bypass")
    assert report.status == InvestigationStatus.INSUFFICIENT_EVIDENCE
    assert report.breaks == []
    registry.close()


def test_parse_errors_surfaced_without_zeroing_breaks(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE positions_and_cash SET expected_cash = 'NOT_A_NUMBER' WHERE id = 1")
    conn.commit()
    conn.close()

    mcp = ReadOnlyLedgerMCPServer(db_path)
    summary = mcp.get_break_summary()
    assert summary["break_count"] == 0
    assert len(summary["parse_errors"]) == 1