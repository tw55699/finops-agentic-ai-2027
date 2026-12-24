from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import hashlib
import json
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .mcp_server import ReadOnlyLedgerMCPServer
from .schemas import ToolCallRecord, ToolErrorPayload


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuditChainArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=100, ge=1, le=1000)


class IntakeRecordArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=256)


class ToolSpec:
    def __init__(
        self,
        name: str,
        args_model: type[BaseModel],
        handler: Callable[[BaseModel], dict[str, Any]],
        timeout_s: float = 2.0,
    ) -> None:
        self.name = name
        self.args_model = args_model
        self.handler = handler
        self.timeout_s = timeout_s


class ReadOnlyToolRegistry:
    """Typed tool registry with per-tool timeouts, structured errors, and tool-call dedup."""

    def __init__(self, mcp_server: ReadOnlyLedgerMCPServer) -> None:
        self.mcp = mcp_server
        self._tool_cache: dict[str, tuple[str | None, dict[str, Any]]] = {}
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mcp-tool")
        self._tools: dict[str, ToolSpec] = {
            "get_positions_and_cash": ToolSpec(
                "get_positions_and_cash",
                EmptyArgs,
                lambda _: self.mcp.get_positions_and_cash(),
                timeout_s=2.0,
            ),
            "get_audit_chain_status": ToolSpec(
                "get_audit_chain_status",
                AuditChainArgs,
                lambda args: self.mcp.get_audit_chain_status(limit=args.limit),
                timeout_s=2.0,
            ),
            "get_break_summary": ToolSpec(
                "get_break_summary",
                EmptyArgs,
                lambda _: self.mcp.get_break_summary(),
                timeout_s=2.0,
            ),
            "get_intake_record": ToolSpec(
                "get_intake_record",
                IntakeRecordArgs,
                lambda args: self.mcp.get_intake_record(idempotency_key=args.idempotency_key),
                timeout_s=2.0,
            ),
        }

    @staticmethod
    def compute_args_hash(tool_name: str, raw_args: dict[str, Any]) -> str:
        canonical = json.dumps({"tool": tool_name, "args": raw_args}, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def call_tool(
        self,
        *,
        step_number: int,
        tool_name: str,
        raw_args: dict[str, Any] | None = None,
        remaining_deadline_s: float | None = None,
    ) -> ToolCallRecord:
        started = time.monotonic()
        args_dict = raw_args if isinstance(raw_args, dict) else {}
        args_hash = self.compute_args_hash(tool_name, args_dict)

        spec = self._tools.get(tool_name)
        if spec is None:
            return ToolCallRecord(
                step_number=step_number,
                tool_name=tool_name,
                args_hash=args_hash,
                ok=False,
                duration_ms=(time.monotonic() - started) * 1000.0,
                error=ToolErrorPayload(code="UNKNOWN_TOOL", message=f"Unknown tool: {tool_name}"),
            )

        try:
            validated_args = spec.args_model.model_validate(args_dict)
        except ValidationError as exc:
            return ToolCallRecord(
                step_number=step_number,
                tool_name=tool_name,
                args_hash=args_hash,
                ok=False,
                duration_ms=(time.monotonic() - started) * 1000.0,
                error=ToolErrorPayload(
                    code="INVALID_TOOL_ARGS",
                    message=f"Malformed arguments for {tool_name}: {exc.error_count()} error(s)",
                ),
            )

        cache_key = f"{tool_name}:{args_hash}"
        if cache_key in self._tool_cache:
            cached_ev_id, cached_result = self._tool_cache[cache_key]
            return ToolCallRecord(
                step_number=step_number,
                tool_name=tool_name,
                args_hash=args_hash,
                deduplicated=True,
                ok=True,
                duration_ms=(time.monotonic() - started) * 1000.0,
                evidence_id=cached_ev_id,
                result_summary=cached_result,
            )

        effective_timeout = spec.timeout_s
        if remaining_deadline_s is not None:
            if remaining_deadline_s <= 0:
                return ToolCallRecord(
                    step_number=step_number,
                    tool_name=tool_name,
                    args_hash=args_hash,
                    ok=False,
                    duration_ms=0.0,
                    error=ToolErrorPayload(
                        code="DEADLINE_EXCEEDED",
                        message="Investigation wall-clock deadline expired before tool execution",
                    ),
                )
            effective_timeout = min(effective_timeout, remaining_deadline_s)

        future = self._executor.submit(spec.handler, validated_args)
        try:
            result = future.result(timeout=effective_timeout)
        except FuturesTimeoutError:
            future.cancel()
            return ToolCallRecord(
                step_number=step_number,
                tool_name=tool_name,
                args_hash=args_hash,
                ok=False,
                duration_ms=(time.monotonic() - started) * 1000.0,
                error=ToolErrorPayload(
                    code="TOOL_TIMEOUT",
                    message=f"{tool_name} exceeded timeout of {effective_timeout:.2f}s",
                    retryable=True,
                ),
            )
            _ = retryable_error
        except Exception as exc:
            return ToolCallRecord(
                step_number=step_number,
                tool_name=tool_name,
                args_hash=args_hash,
                ok=False,
                duration_ms=(time.monotonic() - started) * 1000.0,
                error=ToolErrorPayload(
                    code="TOOL_EXECUTION_ERROR",
                    message=str(exc),
                ),
            )

        evidence_id = result.get("evidence_id") if isinstance(result, dict) else None
        self._tool_cache[cache_key] = (evidence_id, result)
        return ToolCallRecord(
            step_number=step_number,
            tool_name=tool_name,
            args_hash=args_hash,
            ok=True,
            duration_ms=(time.monotonic() - started) * 1000.0,
            evidence_id=evidence_id,
            result_summary=result,
        )

    def close(self) -> None:
        self._executor.shutdown(wait=False)