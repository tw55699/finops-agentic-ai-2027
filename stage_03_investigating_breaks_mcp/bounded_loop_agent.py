from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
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

# Planner callable receives (step_number, history_so_far) and returns either:
#   {"action": "tool", "tool_name": "...", "args": {...}}
#   {"action": "finish", "breaks": [...], "unresolved_questions": [...], "summary": "..."}
PlannerFn = Callable[[int, list[ToolCallRecord]], dict[str, Any]]


@dataclass(frozen=True)
class LoopConfig:
    max_steps: int = 6
    wall_clock_deadline_s: float = 15.0
    max_repeated_tool_calls: int = 3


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
        return {
            "action": "finish",
            "breaks": [],
            "unresolved_questions": [
                "Confirm custodian SWIFT MT940 settlement feed vs. ledger payout timing."
            ],
            "summary": "Completed read-only evidence collection across break summary, positions, and audit chain.",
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
            decision = self.planner(steps_used, history)
            action = decision.get("action")

            if action == "finish":
                breaks = self._validate_breaks(decision.get("breaks", []), collected_evidence_ids)
                unresolved = list(decision.get("unresolved_questions", []))
                status = (
                    InvestigationStatus.COMPLETED
                    if collected_evidence_ids
                    else InvestigationStatus.INSUFFICIENT_EVIDENCE
                )
                if not collected_evidence_ids:
                    unresolved.append("No tool evidence IDs were collected during investigation.")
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
    def _validate_breaks(
        raw_breaks: Any, valid_evidence_ids: list[str]
    ) -> list[BreakFinding]:
        if not isinstance(raw_breaks, list):
            return []
        valid_set = set(valid_evidence_ids)
        findings: list[BreakFinding] = []
        for item in raw_breaks:
            if not isinstance(item, dict):
                continue
            cited = [eid for eid in item.get("evidence_ids", []) if eid in valid_set]
            if not cited:
                # Reject ungrounded LLM claims; force UNRESOLVED downgrade if needed
                continue
            findings.append(
                BreakFinding(
                    break_id=str(item["break_id"]),
                    account=item.get("account"),
                    instrument=item.get("instrument"),
                    expected_amount=Decimal(str(item["expected_amount"])),
                    actual_amount=Decimal(str(item["actual_amount"])),
                    variance=Decimal(str(item["variance"])),
                    root_cause=str(item["root_cause"]),
                    root_cause_status=RootCauseStatus(
                        item.get("root_cause_status", RootCauseStatus.PARTIALLY_IDENTIFIED.value)
                    ),
                    evidence_ids=cited,
                    supporting_results=item.get("supporting_results", {}),
                    confidence=float(item.get("confidence", 0.5)),
                    unresolved_questions=list(item.get("unresolved_questions", [])),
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