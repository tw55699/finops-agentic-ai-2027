from __future__ import annotations

from decimal import Decimal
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


def _make_seeded_db(tmp_path: Path, *, include_positions: bool = True) -> Path:
    db_path = tmp_path / "finops_ledger.db"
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
        INSERT INTO audit_ledger (created_at_utc, event_type, payload_json, prev_hash, entry_hash)
        VALUES
            ('2026-12-24T05:30:00Z', 'UNRECORDED_PAYOUT', '{"trade_id":"SETT-0530"}', '0000', 'aaaa'),
            ('2026-12-24T05:31:00Z', 'ANOMALOUS_BORROW_FEE', '{"trade_id":"FEE-0530"}', 'aaaa', 'bbbb');
        """
    )
    if include_positions:
        conn.executescript(
            """
            CREATE TABLE positions_and_cash (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account TEXT NOT NULL,
                instrument TEXT NOT NULL,
                cash_deficit_usd TEXT NOT NULL,
                unaccounted_shares TEXT NOT NULL
            );
            INSERT INTO positions_and_cash (account, instrument, cash_deficit_usd, unaccounted_shares)
            VALUES ('PB-USD-01', 'US88160R1014', '4200000.00', '15000');
            """
        )
    conn.commit()
    conn.close()
    return db_path


def test_missing_db_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        ReadOnlyLedgerMCPServer(tmp_path / "does_not_exist.db")


def test_read_only_connection_blocks_writes_ddl_and_attach(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)

    blocked_statements = [
        "INSERT INTO audit_ledger (created_at_utc, event_type, payload_json, prev_hash, entry_hash) VALUES ('x','y','{}','0','1')",
        "UPDATE audit_ledger SET event_type = 'TAMPERED'",
        "DELETE FROM audit_ledger",
        "DROP TABLE audit_ledger",
        "ATTACH DATABASE ':memory:' AS stolen",
    ]
    for sql in blocked_statements:
        with pytest.raises(sqlite3.DatabaseError):
            with mcp._open_read_only() as conn:
                conn.execute(sql)


def test_mcp_and_direct_query_parity(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)

    mcp_positions = mcp.get_positions_and_cash()["rows"]
    mcp_audit = mcp.get_audit_chain_status(limit=50)["entries"]

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    direct_positions = [dict(r) for r in conn.execute("SELECT * FROM positions_and_cash ORDER BY id")]
    direct_audit = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, created_at_utc, event_type, prev_hash, entry_hash, payload_json
            FROM audit_ledger
            ORDER BY id ASC
            LIMIT 50
            """
        )
    ]
    conn.close()

    assert mcp_positions == direct_positions
    assert mcp_audit == direct_audit


def test_empty_positions_table_handled_gracefully(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path, include_positions=False)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    res = mcp.get_positions_and_cash()
    assert res["count"] == 0
    assert res["rows"] == []
    assert res["evidence_id"].startswith("ev_positions_and_cash_")


def test_business_message_dedup_separate_from_tool_call_dedup(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    first = mcp.record_intake_arrival(
        idempotency_key="idem_sett_0530",
        trade_id="SETT-0530",
        message_type="MT541",
        source_system="SWIFT",
        audit_entry_id=1,
    )
    second = mcp.record_intake_arrival(
        idempotency_key="idem_sett_0530",
        trade_id="SETT-0530",
        message_type="MT541",
        source_system="SWIFT",
        audit_entry_id=2,
    )

    assert first.status == IntakeStatus.NEW_ARRIVAL
    assert first.should_investigate is True
    assert second.status == IntakeStatus.DUPLICATE_SUPPRESSED
    assert second.should_investigate is False
    assert second.arrival_count == 2
    assert second.last_audit_entry_id == 2

    agent = BoundedBreakInvestigator(mcp, registry=registry)
    dup_report = agent.investigate_arrival(second)
    assert dup_report.steps_used == 0
    assert dup_report.tool_calls_used == 0

    call_1 = registry.call_tool(step_number=1, tool_name="get_positions_and_cash", raw_args={})
    call_2 = registry.call_tool(step_number=2, tool_name="get_positions_and_cash", raw_args={})
    assert call_1.ok and not call_1.deduplicated
    assert call_2.ok and call_2.deduplicated
    assert call_1.evidence_id == call_2.evidence_id
    registry.close()


def test_tool_registry_errors_and_malformed_args(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    unknown = registry.call_tool(step_number=1, tool_name="drop_all_tables", raw_args={})
    assert not unknown.ok
    assert unknown.error is not None
    assert unknown.error.code == "UNKNOWN_TOOL"

    bad_limit = registry.call_tool(step_number=2, tool_name="get_audit_chain_status", raw_args={"limit": 0})
    assert not bad_limit.ok
    assert bad_limit.error is not None
    assert bad_limit.error.code == "INVALID_TOOL_ARGS"

    extra_arg = registry.call_tool(step_number=3, tool_name="get_positions_and_cash", raw_args={"unexpected": 1})
    assert not extra_arg.ok
    assert extra_arg.error is not None
    assert extra_arg.error.code == "INVALID_TOOL_ARGS"
    registry.close()


def test_tool_timeout_returns_structured_error(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    def _slow_handler(_args):
        time.sleep(0.2)
        return {"evidence_id": "ev_slow", "rows": []}

    registry._tools["get_positions_and_cash"].handler = _slow_handler
    registry._tools["get_positions_and_cash"].timeout_s = 0.02

    rec = registry.call_tool(step_number=1, tool_name="get_positions_and_cash", raw_args={})
    assert not rec.ok
    assert rec.error is not None
    assert rec.error.code == "TOOL_TIMEOUT"
    assert rec.error.retryable is True
    registry.close()


def test_max_steps_cap_returns_partial_report(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    agent = BoundedBreakInvestigator(
        mcp,
        registry=registry,
        planner=lambda step, hist: {"action": "tool", "tool_name": "get_break_summary", "args": {}},
        config=LoopConfig(max_steps=4, max_repeated_tool_calls=99),
    )
    report = agent.run_investigation(idempotency_key="idem_cap_test")
    assert report.status == InvestigationStatus.MAX_STEPS_REACHED
    assert report.steps_used == 4
    assert report.breaks == []
    assert report.unresolved_questions
    registry.close()


def test_repeated_tool_requests_halt_with_insufficient_evidence(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    agent = BoundedBreakInvestigator(
        mcp,
        registry=registry,
        planner=lambda step, hist: {"action": "tool", "tool_name": "get_break_summary", "args": {}},
        config=LoopConfig(max_steps=6, max_repeated_tool_calls=3),
    )
    report = agent.run_investigation()
    assert report.status == InvestigationStatus.INSUFFICIENT_EVIDENCE
    assert report.tool_calls_used == 3
    assert report.breaks == []
    registry.close()


def test_wall_clock_deadline_not_reset_by_tool_calls(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    def _slow_planner(step: int, hist):
        time.sleep(0.05)
        return {"action": "tool", "tool_name": "get_positions_and_cash", "args": {}}

    agent = BoundedBreakInvestigator(
        mcp,
        registry=registry,
        planner=_slow_planner,
        config=LoopConfig(max_steps=6, wall_clock_deadline_s=0.06, max_repeated_tool_calls=99),
    )
    report = agent.run_investigation()
    assert report.status == InvestigationStatus.TIMEOUT
    registry.close()


def test_evidence_traceability_filters_ungrounded_and_keeps_valid(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    def _planner(step: int, hist):
        if step == 1:
            return {"action": "tool", "tool_name": "get_break_summary", "args": {}}
        ev_id = hist[0].evidence_id
        return {
            "action": "finish",
            "breaks": [
                {
                    "break_id": "BRK-CASH-0530",
                    "account": "PB-USD-01",
                    "instrument": "US88160R1014",
                    "expected_amount": "0.00",
                    "actual_amount": "-4200000.00",
                    "variance": "-4200000.00",
                    "root_cause": "Unrecorded settlement payout and fee anomaly",
                    "root_cause_status": "PARTIALLY_IDENTIFIED",
                    "evidence_ids": [ev_id],
                    "confidence": 0.8,
                },
                {
                    "break_id": "BRK-HALLUCINATED",
                    "expected_amount": "0",
                    "actual_amount": "999",
                    "variance": "-999",
                    "root_cause": "Invented claim",
                    "evidence_ids": ["ev_does_not_exist"],
                    "confidence": 0.99,
                },
            ],
            "unresolved_questions": ["Verify SWIFT MT940 value date."],
            "summary": "Grounded cash break; dropped ungrounded claim.",
        }

    agent = BoundedBreakInvestigator(mcp, registry=registry, planner=_planner)
    report = agent.run_investigation()
    assert report.status == InvestigationStatus.COMPLETED
    assert [b.break_id for b in report.breaks] == ["BRK-CASH-0530"]
    assert report.breaks[0].variance == Decimal("-4200000.00")
    registry.close()