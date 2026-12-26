from __future__ import annotations

from decimal import Decimal
import math
import pytest

from stage_03_investigating_breaks_mcp.bounded_loop_agent import (
    BoundedBreakInvestigator,
    LoopConfig,
)
from stage_03_investigating_breaks_mcp.schemas import (
    InvestigationStatus,
    ToolCallRecord,
)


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