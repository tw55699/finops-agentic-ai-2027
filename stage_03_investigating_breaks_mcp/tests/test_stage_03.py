from __future__ import annotations

from decimal import Decimal
import hashlib
import json
import math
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
from stage_03_investigating_breaks_mcp.schemas import ToolCallRecord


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


def test_empty_positions_table_returns_insufficient_evidence(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path, include_positions=False)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)
    agent = BoundedBreakInvestigator(mcp, registry=registry)
    report = agent.run_investigation(idempotency_key="idem_empty")
    assert report.status == InvestigationStatus.INSUFFICIENT_EVIDENCE
    assert report.breaks == []
    registry.close()


def test_verify_audit_chain_scope_and_tamper_detection(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)

    partial = mcp.verify_audit_chain(limit=1)
    assert partial["entries_checked"] == 1
    assert partial["total_entries_in_ledger"] >= 3
    assert partial["truncated"] is True
    assert partial["complete_chain_checked"] is False
    assert partial["verification_scope"] == "partial_limit"

    full = mcp.verify_audit_chain(limit=1000)
    assert full["complete_chain_checked"] is True
    assert full["verification_scope"] == "full"
    assert full["chain_valid"] is True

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


def test_business_message_dedup_exception_retry_and_cap(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    first = mcp.record_intake_arrival(
        idempotency_key="idem_retry_01",
        trade_id="SETT-0530-01",
        message_type="MT541",
        source_system="SWIFT",
        audit_entry_id=1,
    )
    assert first.status == IntakeStatus.NEW_ARRIVAL
    assert first.should_investigate is True

    mcp.update_intake_outcome(
        idempotency_key="idem_retry_01",
        processing_status="EXCEPTION",
        outcome_json='{"status":"INSUFFICIENT_EVIDENCE"}',
    )

    retry_1 = mcp.record_intake_arrival(
        idempotency_key="idem_retry_01",
        trade_id="SETT-0530-01",
        message_type="MT541",
        source_system="SWIFT",
        max_exception_retries=1,
    )
    assert retry_1.should_investigate is True

    retry_2 = mcp.record_intake_arrival(
        idempotency_key="idem_retry_01",
        trade_id="SETT-0530-01",
        message_type="MT541",
        source_system="SWIFT",
        max_exception_retries=1,
    )
    assert retry_2.should_investigate is False
    registry.close()


def test_tool_registry_errors_and_malformed_args(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    assert registry.call_tool(step_number=1, tool_name="drop_all_tables", raw_args={}).error.code == "UNKNOWN_TOOL"
    assert registry.call_tool(step_number=2, tool_name="get_audit_chain_status", raw_args={"limit": 0}).error.code == "INVALID_TOOL_ARGS"
    assert registry.call_tool(step_number=3, tool_name="get_positions_and_cash", raw_args={"unexpected": 1}).error.code == "INVALID_TOOL_ARGS"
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
    registry.close()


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


def test_planner_exception_and_non_dict_return_structured_error(tmp_path: Path) -> None:
    db_path = _make_seeded_db(tmp_path)
    mcp = ReadOnlyLedgerMCPServer(db_path)
    registry = ReadOnlyToolRegistry(mcp)

    def _boom(_step, _hist):
        raise RuntimeError("planner exploded")

    agent_boom = BoundedBreakInvestigator(mcp, registry=registry, planner=_boom)
    rep_boom = agent_boom.run_investigation(idempotency_key="idem_boom")
    assert rep_boom.status == InvestigationStatus.TOOL_ERROR
    assert "RuntimeError" in rep_boom.summary

    agent_none = BoundedBreakInvestigator(mcp, registry=registry, planner=lambda _s, _h: None)
    rep_none = agent_none.run_investigation(idempotency_key="idem_none")
    assert rep_none.status == InvestigationStatus.TOOL_ERROR
    assert "non-dict" in rep_none.summary
    registry.close()


def test_evidence_validation_rejects_missing_or_unknown_break_type_and_malformed_items(tmp_path: Path) -> None:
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
                    "break_id": "BRK-NO-TYPE",
                    "account": "PB-PRIME-01",
                    "instrument": "US88160R1014",
                    "expected_amount": "4200000.00",
                    "actual_amount": "0.00",
                    "variance": "-4200000.00",
                    "root_cause": "Missing break_type",
                    "evidence_ids": [pos_ev],
                },
                {
                    "break_id": "BRK-BAD-TYPE",
                    "account": "PB-PRIME-01",
                    "instrument": "US88160R1014",
                    "expected_amount": "15000",
                    "actual_amount": "0",
                    "variance": "-15000",
                    "root_cause": "Unsupported break_type 'shares'",
                    "evidence_ids": [pos_ev],
                    "supporting_results": {"break_type": "shares"},
                },
                {
                    "break_id": "BRK-AUDIT-ONLY",
                    "account": "PB-PRIME-01",
                    "instrument": "US88160R1014",
                    "expected_amount": "4200000.00",
                    "actual_amount": "0.00",
                    "variance": "-4200000.00",
                    "root_cause": "Cited audit evidence only",
                    "evidence_ids": [audit_ev],
                    "supporting_results": {"break_type": "cash"},
                },
                {
                    "break_id": "BRK-MALFORMED",
                    "account": "PB-PRIME-01",
                    "expected_amount": "NaN",
                    "actual_amount": "0.00",
                    "root_cause": "Missing variance and NaN",
                    "evidence_ids": [pos_ev],
                    "supporting_results": {"break_type": "cash"},
                },
            ],
            "summary": "All invalid findings should be rejected.",
        }

    agent = BoundedBreakInvestigator(mcp, registry=registry, planner=_planner)
    report = agent.run_investigation(idempotency_key="idem_strict_types")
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


def _cash_history_record(evidence_id: str = "EV-POS-1") -> ToolCallRecord:
    return ToolCallRecord(
        step_number=1,
        tool_name="get_break_summary",
        args_hash="abc123",
        ok=True,
        evidence_id=evidence_id,
        result_summary={
            "position_breaks": [
                {
                    "account_id": "ACCT-1",
                    "asset_key": "USD",
                    "expected_cash": "4200000.00",
                    "observed_cash": "0.00",
                }
            ]
        },
    )


def _qty_history_record(evidence_id: str = "EV-QTY-1") -> ToolCallRecord:
    return ToolCallRecord(
        step_number=1,
        tool_name="get_break_summary",
        args_hash="def456",
        ok=True,
        evidence_id=evidence_id,
        result_summary={
            "position_breaks": [
                {
                    "account_id": "ACCT-1",
                    "asset_key": "AAPL",
                    "expected_qty": "15000",
                    "observed_qty": "0",
                }
            ]
        },
    )


def _base_cash_finding(confidence: object) -> dict[str, object]:
    return {
        "break_id": "BRK-CASH-001",
        "account": "ACCT-1",
        "instrument": "USD",
        "expected_amount": "4200000.00",
        "actual_amount": "0.00",
        "variance": "-4200000.00",
        "root_cause": "Unsettled cash deficit",
        "evidence_ids": ["EV-POS-1"],
        "supporting_results": {"break_type": "cash"},
        "confidence": confidence,
    }


@pytest.mark.parametrize(
    "bad_confidence",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        "nan",
        "NaN",
        "NAN",
        "inf",
        "+inf",
        "-inf",
        "Infinity",
        "+Infinity",
        "-Infinity",
        "not-a-number",
        "",
        "   ",
        True,
        False,
        {"value": 0.9},
        [0.9],
    ],
)
def test_validate_breaks_rejects_non_finite_and_invalid_confidence_to_default(
    bad_confidence: object,
) -> None:
    history = [_cash_history_record("EV-POS-1")]
    findings = BoundedBreakInvestigator._validate_breaks(
        [_base_cash_finding(bad_confidence)],
        ["EV-POS-1"],
        history=history,
        strict_content_check=True,
    )

    assert len(findings) == 1
    assert math.isfinite(findings[0].confidence)
    assert findings[0].confidence == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("raw_confidence", "expected_clamped"),
    [
        (-0.25, 0.0),
        ("-0.25", 0.0),
        (1.5, 1.0),
        ("1.5", 1.0),
        ("0.85", 0.85),
        (0, 0.0),
        (1, 1.0),
    ],
)
def test_validate_breaks_clamps_valid_confidence_values(
    raw_confidence: object,
    expected_clamped: float,
) -> None:
    history = [_cash_history_record("EV-POS-1")]
    findings = BoundedBreakInvestigator._validate_breaks(
        [_base_cash_finding(raw_confidence)],
        ["EV-POS-1"],
        history=history,
        strict_content_check=True,
    )

    assert len(findings) == 1
    assert findings[0].confidence == pytest.approx(expected_clamped)
    assert findings[0].variance == Decimal("-4200000.00")


def test_validate_breaks_ignores_unhashable_evidence_ids_and_keeps_valid() -> None:
    history = [_cash_history_record("EV-POS-1")]
    finding = _base_cash_finding(0.9)
    finding["evidence_ids"] = [{"nested": "dict"}, ["EV-POS-1"], 42, "EV-POS-1"]

    findings = BoundedBreakInvestigator._validate_breaks(
        [finding],
        [{"bad": "valid_id"}, "EV-POS-1"],
        history=history,
        strict_content_check=True,
    )

    assert len(findings) == 1
    assert findings[0].evidence_ids == ["EV-POS-1"]


def test_validate_breaks_rejects_only_unhashable_evidence_ids() -> None:
    history = [_cash_history_record("EV-POS-1")]
    finding = _base_cash_finding(0.9)
    finding["evidence_ids"] = [{"nested": "dict"}]

    findings = BoundedBreakInvestigator._validate_breaks(
        [finding],
        ["EV-POS-1"],
        history=history,
        strict_content_check=True,
    )

    assert findings == []


@pytest.mark.parametrize("bad_break_type", [["cash"], {"type": "cash"}, 123, None, "", True])
def test_validate_breaks_rejects_non_string_or_invalid_break_type(
    bad_break_type: object,
) -> None:
    history = [_cash_history_record("EV-POS-1")]
    finding = _base_cash_finding(0.8)
    finding["supporting_results"] = {"break_type": bad_break_type}

    findings = BoundedBreakInvestigator._validate_breaks(
        [finding],
        ["EV-POS-1"],
        history=history,
        strict_content_check=True,
    )

    assert findings == []


def test_validate_breaks_rejects_unhashable_root_cause_status() -> None:
    history = [_cash_history_record("EV-POS-1")]
    finding = _base_cash_finding(0.8)
    finding["root_cause_status"] = {"status": "OPEN"}

    findings = BoundedBreakInvestigator._validate_breaks(
        [finding],
        ["EV-POS-1"],
        history=history,
        strict_content_check=True,
    )

    assert findings == []


def test_validate_breaks_catches_pydantic_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stage_03_investigating_breaks_mcp import bounded_loop_agent as agent_mod
    from pydantic import ValidationError

    def _boom(**_: object) -> object:
        raise ValidationError.from_exception_data("BreakFinding", [])

    monkeypatch.setattr(agent_mod, "BreakFinding", _boom)

    history = [_qty_history_record("EV-QTY-1")]
    finding = {
        "break_id": "BRK-QTY-002",
        "account": "ACCT-1",
        "instrument": "AAPL",
        "expected_amount": "15000",
        "actual_amount": "0",
        "variance": "-15000",
        "root_cause": "Missing shares",
        "evidence_ids": ["EV-QTY-1"],
        "supporting_results": {"break_type": "quantity"},
        "confidence": 0.8,
        "unresolved_questions": ["Verify stock loan recall"],
    }

    findings = BoundedBreakInvestigator._validate_breaks(
        [finding],
        ["EV-QTY-1"],
        history=history,
        strict_content_check=True,
    )

    assert findings == []


def test_run_investigation_handles_malformed_planner_findings_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _DummyMCP:
        def get_break_summary(self) -> dict[str, object]:
            return {
                "position_breaks": [
                    {
                        "account_id": "ACCT-1",
                        "asset_key": "USD",
                        "expected_cash": "4200000.00",
                        "observed_cash": "0.00",
                    }
                ]
            }

    steps = 0

    def _malformed_planner(_step: int, _history: list[ToolCallRecord]) -> dict[str, object]:
        nonlocal steps
        steps += 1
        if steps == 1:
            return {"action": "tool", "tool_name": "get_break_summary", "args": {}}
        return {
            "action": "finish",
            "breaks": [
                {
                    "break_id": "BRK-CASH-001",
                    "account": "ACCT-1",
                    "instrument": "USD",
                    "expected_amount": "4200000.00",
                    "actual_amount": "0.00",
                    "variance": "-4200000.00",
                    "root_cause": "Bad break_type",
                    "evidence_ids": [{"bad": "id"}, "EV-1"],
                    "supporting_results": {"break_type": ["cash"]},
                    "confidence": float("nan"),
                }
            ],
            "summary": "Malformed candidate",
        }

    investigator = BoundedBreakInvestigator(
        mcp_server=_DummyMCP(),  # type: ignore[arg-type]
        planner=_malformed_planner,
        config=LoopConfig(max_steps=4),
    )

    # Force deterministic evidence_id on the dummy tool record if registry mocks it
    orig_call_tool = investigator.registry.call_tool

    def _wrapped_call_tool(*args: object, **kwargs: object) -> ToolCallRecord:
        rec = orig_call_tool(*args, **kwargs)  # type: ignore[arg-type]
        return rec.model_copy(update={"ok": True, "evidence_id": "EV-1", "error": None})

    monkeypatch.setattr(investigator.registry, "call_tool", _wrapped_call_tool)

    report = investigator.run_investigation(idempotency_key="IDEMP-1")
    assert report.status == InvestigationStatus.INSUFFICIENT_EVIDENCE
    assert report.breaks == []