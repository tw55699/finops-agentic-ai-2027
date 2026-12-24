from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class IntakeStatus(str, Enum):
    NEW_ARRIVAL = "NEW_ARRIVAL"
    DUPLICATE_SUPPRESSED = "DUPLICATE_SUPPRESSED"


class InvestigationStatus(str, Enum):
    COMPLETED = "COMPLETED"
    MAX_STEPS_REACHED = "MAX_STEPS_REACHED"
    TIMEOUT = "TIMEOUT"
    TOOL_ERROR = "TOOL_ERROR"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class RootCauseStatus(str, Enum):
    ROOT_CAUSE_IDENTIFIED = "ROOT_CAUSE_IDENTIFIED"
    PARTIALLY_IDENTIFIED = "PARTIALLY_IDENTIFIED"
    UNRESOLVED = "UNRESOLVED"


class IntakeDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: IntakeStatus
    idempotency_key: str
    trade_id: str
    arrival_count: int = Field(ge=1)
    processing_status: str
    first_seen_utc: str
    last_seen_utc: str
    last_audit_entry_id: int | None = None
    should_investigate: bool


class ToolErrorPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    retryable: bool = False


class ToolCallRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_id: str = Field(default_factory=lambda: f"call_{uuid4().hex[:12]}")
    step_number: int = Field(ge=1)
    tool_name: str
    args_hash: str
    deduplicated: bool = False
    ok: bool = True
    duration_ms: float = Field(ge=0.0)
    evidence_id: str | None = None
    result_summary: dict[str, Any] = Field(default_factory=dict)
    error: ToolErrorPayload | None = None


class BreakFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    break_id: str
    account: str | None = None
    instrument: str | None = None
    expected_amount: Decimal
    actual_amount: Decimal
    variance: Decimal
    root_cause: str
    root_cause_status: RootCauseStatus = RootCauseStatus.UNRESOLVED
    evidence_ids: list[str] = Field(min_length=1)
    supporting_results: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(ge=0.0, le=1.0)
    unresolved_questions: list[str] = Field(default_factory=list)


class InvestigationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    investigation_id: str = Field(default_factory=lambda: f"inv_{uuid4().hex[:12]}")
    idempotency_key: str | None = None
    status: InvestigationStatus
    steps_used: int = Field(ge=0)
    tool_calls_used: int = Field(ge=0)
    elapsed_ms: float = Field(ge=0.0)
    created_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    breaks: list[BreakFinding] = Field(default_factory=list)
    tool_call_history: list[ToolCallRecord] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    summary: str = ""