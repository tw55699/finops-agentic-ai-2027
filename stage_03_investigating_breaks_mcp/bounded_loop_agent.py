from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import time
from typing import Any

from .mcp_server import ReadOnlyLedgerMCPServer
from .schemas import (
    BreakFinding,
    IntakeDecision,
    InvestigationReport,
    InvestigationStatus,
    RootCauseStatus,
    ToolCallRecord,
)
from .tool_registry import ReadOnlyToolRegistry

PlannerFn = Callable[[int, list[ToolCallRecord]], dict[str, Any]]


@dataclass(frozen=True)
class LoopConfig:
    max_steps: int = 6
    wall_clock_deadline_s: float = 15.0
    max_repeated_tool_calls: int = 3
    planner_timeout_s: float = 5.0
    strict_evidence_content_check: bool = True


def _safe_decimal(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return None


class BoundedBreakInvestigator:
    """Bounded ReAct-style break investigator backed by read-only MCP tools."""

    def __init__(
        self,
        mcp_server: ReadOnlyLedgerMCPServer,
        registry: ReadOnlyToolRegistry | None = None,
        planner: PlannerFn | None = None,
        config: LoopConfig | None = None,
    ) -> None:
        self.mcp = mcp_server
        self.registry = registry or ReadOnlyToolRegistry(mcp_server)
        self.planner = planner or self._default_deterministic_planner
        self.config = config or LoopConfig()

    @staticmethod
    def _default_deterministic_planner(
        step: int, history: list[ToolCallRecord]
    ) -> dict[str, Any]:
        called = {r.tool_name for r in history if r.ok}
        if "get_break_summary" not in called:
            return {"action": "tool", "tool_name": "get_break_summary", "args": {}}
        if "get_positions_and_cash" not in called:
            return {"action": "tool", "tool_name": "get_positions_and_cash", "args": {}}
        if "get_audit_chain_status" not in called:
            return {"action": "tool", "tool_name": "get_audit_chain_status", "args": {"limit": 100}}

        summary_record = next(
            (r for r in history if r.tool_name == "get_break_summary" and r.ok),
            None,
        )
        breaks: list[dict[str, Any]] = []
        if summary_record and summary_record.evidence_id:
            raw_breaks = summary_record.result_summary.get("position_breaks") or []
            for idx, b in enumerate(raw_breaks, start=1):
                expected_cash = Decimal(str(b.get("expected_cash", "0")))
                observed_cash = Decimal(str(b.get("observed_cash", "0")))
                expected_qty = Decimal(str(b.get("expected_qty", "0")))
                observed_qty = Decimal(str(b.get("observed_qty", "0")))
                breaks.append(
                    {
                        "break_id": f"BRK-{idx:03d}",
                        "account": b.get("account_id") or b.get("account"),
                        "instrument": b.get("asset_key") or b.get("instrument"),
                        "expected_amount": str(expected_cash),
                        "actual_amount": str(observed_cash),
                        "variance": str(observed_cash - expected_cash),
                        "root_cause": b.get("break_reason") or "Ledger variance detected",
                        "root_cause_status": RootCauseStatus.PARTIALLY_IDENTIFIED.value,
                        "evidence_ids": [summary_record.evidence_id],
                        "supporting_results": {
                            "expected_qty": str(expected_qty),
                            "observed_qty": str(observed_qty),
                            "qty_variance": str(observed_qty - expected_qty),
                        },
                        "confidence": 0.75,
                    }
                )

        return {
            "action": "finish",
            "breaks": breaks,
            "unresolved_questions": [
                "Confirm custodian SWIFT MT940 settlement feed vs. ledger payout timing."
            ],
            "summary": (
                f"Collected evidence and derived {len(breaks)} break finding(s)."
                if breaks
                else "Collected evidence, but no position breaks were identified."
            ),
        }

    def investigate_arrival(
        self,
        intake: IntakeDecision,
    ) -> InvestigationReport:
        if not intake.should_investigate:
            return InvestigationReport(
                idempotency_key=intake.idempotency_key,
                status=InvestigationStatus.COMPLETED,
                steps_used=0,
                tool_calls_used=0,
                elapsed_ms=0.0,
                summary=(
                    f"Duplicate business message suppressed (arrival_count={intake.arrival_count}, "
                    f"existing_status={intake.processing_status})."
                ),
            )

        report = self.run_investigation(idempotency_key=intake.idempotency_key)
        outcome_status = "COMPLETED" if report.status == InvestigationStatus.COMPLETED else "EXCEPTION"
        self.mcp.update_intake_outcome(
            idempotency_key=intake.idempotency_key,
            processing_status=outcome_status,
            outcome_json=report.model_dump_json(),
        )
        return report

    def run_investigation(self, idempotency_key: str | None = None) -> InvestigationReport:
        start = time.monotonic()
        deadline = start + self.config.wall_clock_deadline_s
        history: list[ToolCallRecord] = []
        collected_evidence_ids: list[str] = []
        steps_used = 0
        repeat_counts: dict[str, int] = {}

        while steps_used < self.config.max_steps:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return self._build_partial_report(
                    idempotency_key=idempotency_key,
                    status=InvestigationStatus.TIMEOUT,
                    steps_used=steps_used,
                    history=history,
                    evidence_ids=collected_evidence_ids,
                    start=start,
                    summary="Wall-clock deadline reached before investigation completed.",
                )

            steps_used += 1
            planner_budget = min(self.config.planner_timeout_s, remaining)
            try:
                # Note: Python threads cannot be forcibly killed; a hung planner exits
                # the loop cleanly on timeout, but callers should still bound client I/O.
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(self.planner, steps_used, history)
                    decision = future.result(timeout=planner_budget)
            except FuturesTimeoutError:
                timed_out_status = (
                    InvestigationStatus.TIMEOUT
                    if (deadline - time.monotonic()) <= 0
                    else InvestigationStatus.TOOL_ERROR
                )
                return self._build_partial_report(
                    idempotency_key=idempotency_key,
                    status=timed_out_status,
                    steps_used=steps_used,
                    history=history,
                    evidence_ids=collected_evidence_ids,
                    start=start,
                    summary="Planner call timed out before returning a decision.",
                )

            action = decision.get("action")

            if action == "finish":
                breaks = self._validate_breaks(
                    decision.get("breaks", []),
                    collected_evidence_ids,
                    history=history,
                    strict_content_check=self.config.strict_evidence_content_check,
                )
                unresolved = list(decision.get("unresolved_questions", []))
                if not collected_evidence_ids:
                    status = InvestigationStatus.INSUFFICIENT_EVIDENCE
                    unresolved.append("No tool evidence IDs were collected during investigation.")
                elif not breaks:
                    status = InvestigationStatus.INSUFFICIENT_EVIDENCE
                    unresolved.append(
                        "Evidence was collected, but no grounded break findings were produced."
                    )
                else:
                    status = InvestigationStatus.COMPLETED
                return InvestigationReport(
                    idempotency_key=idempotency_key,
                    status=status,
                    steps_used=steps_used,
                    tool_calls_used=len(history),
                    elapsed_ms=(time.monotonic() - start) * 1000.0,
                    breaks=breaks,
                    tool_call_history=history,
                    unresolved_questions=unresolved,
                    summary=str(decision.get("summary", "")),
                )

            if action != "tool":
                return self._build_partial_report(
                    idempotency_key=idempotency_key,
                    status=InvestigationStatus.INSUFFICIENT_EVIDENCE,
                    steps_used=steps_used,
                    history=history,
                    evidence_ids=collected_evidence_ids,
                    start=start,
                    summary=f"Planner emitted unsupported action: {action!r}.",
                )

            tool_name = str(decision.get("tool_name", ""))
            args = decision.get("args") if isinstance(decision.get("args"), dict) else {}

            record = self.registry.call_tool(
                step_number=steps_used,
                tool_name=tool_name,
                raw_args=args,
                remaining_deadline_s=deadline - time.monotonic(),
            )
            history.append(record)

            if record.evidence_id and record.evidence_id not in collected_evidence_ids:
                collected_evidence_ids.append(record.evidence_id)

            if record.error and record.error.code == "DEADLINE_EXCEEDED":
                return self._build_partial_report(
                    idempotency_key=idempotency_key,
                    status=InvestigationStatus.TIMEOUT,
                    steps_used=steps_used,
                    history=history,
                    evidence_ids=collected_evidence_ids,
                    start=start,
                    summary=record.error.message,
                )

            if not record.ok and record.error and record.error.code == "UNKNOWN_TOOL":
                return self._build_partial_report(
                    idempotency_key=idempotency_key,
                    status=InvestigationStatus.TOOL_ERROR,
                    steps_used=steps_used,
                    history=history,
                    evidence_ids=collected_evidence_ids,
                    start=start,
                    summary=record.error.message,
                )

            sig = f"{tool_name}:{record.args_hash}"
            repeat_counts[sig] = repeat_counts.get(sig, 0) + 1
            if repeat_counts[sig] >= self.config.max_repeated_tool_calls:
                return self._build_partial_report(
                    idempotency_key=idempotency_key,
                    status=InvestigationStatus.INSUFFICIENT_EVIDENCE,
                    steps_used=steps_used,
                    history=history,
                    evidence_ids=collected_evidence_ids,
                    start=start,
                    summary=f"Halted repeated identical tool request: {tool_name}.",
                )

        return self._build_partial_report(
            idempotency_key=idempotency_key,
            status=InvestigationStatus.MAX_STEPS_REACHED,
            steps_used=steps_used,
            history=history,
            evidence_ids=collected_evidence_ids,
            start=start,
            summary=f"Reached max_steps={self.config.max_steps} with partial evidence only.",
        )

    @staticmethod
    def _evidence_rows_by_id(history: list[ToolCallRecord]) -> dict[str, list[dict[str, Any]]]:
        mapping: dict[str, list[dict[str, Any]]] = {}
        for rec in history:
            if not rec.ok or not rec.evidence_id:
                continue
            rows: list[dict[str, Any]] = []
            if isinstance(rec.result_summary.get("position_breaks"), list):
                rows.extend(r for r in rec.result_summary["position_breaks"] if isinstance(r, dict))
            if isinstance(rec.result_summary.get("rows"), list):
                rows.extend(r for r in rec.result_summary["rows"] if isinstance(r, dict))
            mapping[rec.evidence_id] = rows
        return mapping

    @classmethod
    def _matches_cited_evidence(
        cls,
        *,
        account: str | None,
        instrument: str | None,
        expected_amount: Decimal,
        actual_amount: Decimal,
        variance: Decimal,
        cited_ids: list[str],
        evidence_rows: dict[str, list[dict[str, Any]]],
    ) -> bool:
        candidate_rows: list[dict[str, Any]] = []
        for eid in cited_ids:
            candidate_rows.extend(evidence_rows.get(eid, []))

        if not candidate_rows:
            return False

        for row in candidate_rows:
            row_acct = row.get("account_id") or row.get("account")
            row_inst = row.get("asset_key") or row.get("instrument")
            if account and row_acct and account != row_acct:
                continue
            if instrument and row_inst and instrument != row_inst:
                continue

            exp_cash = _safe_decimal(row.get("expected_cash"))
            obs_cash = _safe_decimal(row.get("observed_cash"))
            exp_qty = _safe_decimal(row.get("expected_qty"))
            obs_qty = _safe_decimal(row.get("observed_qty"))

            cash_match = (
                exp_cash is not None
                and obs_cash is not None
                and expected_amount == exp_cash
                and actual_amount == obs_cash
                and variance == (obs_cash - exp_cash)
            )
            qty_match = (
                exp_qty is not None
                and obs_qty is not None
                and expected_amount == exp_qty
                and actual_amount == obs_qty
                and variance == (obs_qty - exp_qty)
            )
            if cash_match or qty_match:
                return True

        return False

    @classmethod
    def _validate_breaks(
        cls,
        raw_breaks: Any,
        valid_evidence_ids: list[str],
        *,
        history: list[ToolCallRecord] | None = None,
        strict_content_check: bool = True,
    ) -> list[BreakFinding]:
        if not isinstance(raw_breaks, list):
            return []
        valid_set = set(valid_evidence_ids)
        evidence_rows = cls._evidence_rows_by_id(history or [])
        findings: list[BreakFinding] = []
        for item in raw_breaks:
            if not isinstance(item, dict):
                continue
            cited = [eid for eid in item.get("evidence_ids", []) if eid in valid_set]
            if not cited:
                continue
            expected_amount = Decimal(str(item["expected_amount"]))
            actual_amount = Decimal(str(item["actual_amount"]))
            variance = Decimal(str(item["variance"]))
            account = item.get("account")
            instrument = item.get("instrument")
            status_val = RootCauseStatus(
                item.get("root_cause_status", RootCauseStatus.PARTIALLY_IDENTIFIED.value)
            )
            unresolved_qs = list(item.get("unresolved_questions", []))

            if strict_content_check and any(eid in evidence_rows for eid in cited):
                supported = cls._matches_cited_evidence(
                    account=account,
                    instrument=instrument,
                    expected_amount=expected_amount,
                    actual_amount=actual_amount,
                    variance=variance,
                    cited_ids=cited,
                    evidence_rows=evidence_rows,
                )
                if not supported:
                    # Reject contradicting numbers instead of allowing unverified claims
                    continue

            findings.append(
                BreakFinding(
                    break_id=str(item["break_id"]),
                    account=account,
                    instrument=instrument,
                    expected_amount=expected_amount,
                    actual_amount=actual_amount,
                    variance=variance,
                    root_cause=str(item["root_cause"]),
                    root_cause_status=status_val,
                    evidence_ids=cited,
                    supporting_results=item.get("supporting_results", {}),
                    confidence=float(item.get("confidence", 0.5)),
                    unresolved_questions=unresolved_qs,
                )
            )
        return findings

    @staticmethod
    def _build_partial_report(
        *,
        idempotency_key: str | None,
        status: InvestigationStatus,
        steps_used: int,
        history: list[ToolCallRecord],
        evidence_ids: list[str],
        start: float,
        summary: str,
    ) -> InvestigationReport:
        questions = [
            f"Evidence collected so far: {len(evidence_ids)} artifact(s); root cause not finalized."
        ]
        return InvestigationReport(
            idempotency_key=idempotency_key,
            status=status,
            steps_used=steps_used,
            tool_calls_used=len(history),
            elapsed_ms=(time.monotonic() - start) * 1000.0,
            breaks=[],
            tool_call_history=history,
            unresolved_questions=questions,
            summary=summary,
        )