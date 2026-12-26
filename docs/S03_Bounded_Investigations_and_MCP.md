# Stage 3: Bounded Investigations & Guardrailed MCP-Style Tools

**Repository:** `finops-agentic-ai-2027`  
**Module:** `stage_03_investigating_breaks_mcp/`  
**Status:** Completed — Deterministic Bounded Investigation Prototype (50/50 Stage 3 tests passed)

---

## 1. Objective

Stage 3 adds a bounded investigation layer on top of the Stage 2 SQLite ledger (`data/finops_ledger.db`). Its purpose is to investigate seeded reconciliation breaks—specifically the **$4,200,000 cash deficit** and **15,000-share equity position break**—using controlled database tools, bounded execution, and evidence-validated findings.

The implementation is deliberately described as a **deterministic bounded investigation prototype**. The default planner is deterministic; it is not yet a live LLM-driven ReAct agent. Likewise, the tools are exposed through an in-process MCP-style interface; a live MCP protocol transport server has not been demonstrated.

---

## 2. Architecture

```text
finops-agentic-ai-2027/
├── data/
│   └── finops_ledger.db
├── docs/
│   └── S03_Bounded_Investigations_and_MCP.md
└── stage_03_investigating_breaks_mcp/
    ├── __init__.py
    ├── schemas.py
    ├── mcp_server.py
    ├── tool_registry.py
    ├── bounded_loop_agent.py
    └── tests/
        └── test_stage_03.py
```

| Component | Responsibility |
| :--- | :--- |
| `schemas.py` | Pydantic v2 contracts for intake decisions, tool-call records, break findings, investigation reports, and status enums |
| `mcp_server.py` | Read-only SQLite investigation queries, Stage 2 hash-chain verification, and separate Stage 3 intake deduplication/retry persistence |
| `tool_registry.py` | Allow-listed tool dispatch, argument validation, tool-call deduplication, and timeout handling |
| `bounded_loop_agent.py` | Step/deadline-bounded investigation loop, planner timeout handling, split findings, and strict evidence validation |
| `tests/test_stage_03.py` | Stage 3 integration and regression test suite |

**Read-only boundary:** Investigation queries open SQLite with URI `mode=ro`, enable `PRAGMA query_only = ON`, and install an authorizer that permits read/select/function actions while denying writes, DDL, and `ATTACH`. Stage 3 intake tracking uses a separate read-write connection for idempotency and retry state. The investigation query path is read-only; the complete Stage 3 service is not wholly write-free.

---

## 3. Engineering Decisions

* **Bounded investigation loop:** `LoopConfig` sets `max_steps=6`, `wall_clock_deadline_s=15.0`, `planner_timeout_s=5.0`, and `max_repeated_tool_calls=3` by default. `steps_used` counts planner iterations; `tool_calls_used` counts tool-call records. Reports distinguish completion, insufficient evidence, timeout, tool error, and maximum-step termination.
* **Separate business-message and tool-call deduplication:** `stage3_intake_messages` tracks incoming message idempotency and `EXCEPTION` retry caps using `arrival_count`. The tool registry separately deduplicates repeated tool calls. Stage 3 intake updates do not mutate Stage 2's append-only `audit_ledger`.
* **Read-only database access:** `ReadOnlyLedgerMCPServer._open_read_only()` uses SQLite `mode=ro`, `PRAGMA query_only = ON`, and an authorizer to reject write, DDL, and `ATTACH` operations.
* **Stage 2 schema and audit-chain parity:** Position/cash tools query the Stage 2 `positions_and_cash` table. Numeric parsing rejects missing, boolean, non-finite, or malformed values and reports parse errors rather than silently treating them as zero. Audit-chain verification checks the genesis hash and consecutive links, and reports whether the requested check covered the full chain or only a limited prefix.
* **Split cash and quantity findings:** The deterministic planner emits separate findings for non-zero cash and quantity variances. In the seeded scenario these are cash `4,200,000.00` expected versus `0.00` observed (variance `-4,200,000.00`) and quantity `15,000` expected versus `0` observed (variance `-15,000`). These are synthetic fixture values, not proof of a real operational incident or independently established root cause.
* **Strict evidence validation:** `_validate_breaks()` requires string evidence IDs that match successful tool outputs, a supported `break_type` (`cash` or `quantity`), finite Decimal amounts, and variance arithmetic that matches the corresponding cited position evidence. Audit-only evidence cannot substantiate a cash or quantity finding.
* **Defensive finding validation:** Malformed evidence IDs, break types, root-cause statuses, and finding structures are rejected without crashing the loop. Pydantic `ValidationError`, `TypeError`, and `ValueError` during `BreakFinding` construction are caught and the malformed candidate is skipped.
* **Finite confidence handling:** Confidence must be finite and is constrained to `0.0–1.0`. Invalid values, booleans, `NaN`, and positive/negative infinity default to `0.5`; valid values outside the range are clamped.
* **Timeout limitation:** Planner calls use `ThreadPoolExecutor`. A timed-out call can return control to the investigation loop, but Python cannot forcibly terminate a running thread. Repeated hung calls can leak background threads until process exit. Before connecting an untrusted or live LLM planner, use a process boundary or client/runtime with enforceable request timeouts. Tool-registry thread timeouts have the same general limitation.
* **Intake recovery limitation:** If a process stops after an intake record is marked `RECEIVED` but before its outcome is written, an explicit recovery policy is needed. Such records should not be assumed to retry automatically.

---

## 4. Verification

| Check | Result | Scope |
| :--- | :--- | :--- |
| `test_stage_03.py` | **50 passed in 1.44s** | User-supplied local run of the consolidated integration and regression suite |
| Confidence validation | **Passed** | Non-finite/invalid inputs default to `0.5`; valid values are clamped to `0.0–1.0` |
| Evidence validation | **Passed** | Unhashable/mixed evidence IDs and invalid break types rejected |
| Malformed finding handling | **Passed** | Invalid root-cause status and Pydantic validation failure do not crash the loop |

The 50-test run combines the 13 restored integration tests with the 37-test validation regression suite. Coverage includes read-only enforcement, MCP/direct-query parity, seeded cash and quantity findings, audit-chain verification and tamper detection, intake deduplication and retry caps, tool/planner timeouts and errors, parse-error reporting, `NaN` and positive/negative infinity, malformed confidence strings and objects, booleans, confidence clamping, unhashable evidence IDs, invalid break types, unhashable root-cause status, Pydantic validation failure, and malformed planner findings.

The supplied result establishes the local test outcome only; no GitHub Actions/CI result is asserted.

---

## 5. Quick Commands

1. **Run the Stage 3 unit and integration suite from the repository root:**

```powershell
python -m pytest stage_03_investigating_breaks_mcp/tests/test_stage_03.py -v
```

2. **Initialize or reset the synthetic disk ledger, only when a reset is intended:**

```powershell
python -m data.init_ledger
```

> **Warning — destructive reset:** `data.init_ledger` deletes an existing `data/finops_ledger.db` before recreating and seeding it. Running this command again destroys the current ledger contents. Use it only when you intentionally want to rebuild the synthetic fixture database and do not need to preserve existing data. It is not a harmless refresh.

---

## 6. Stage 4 Handoff

Stage 3 establishes a bounded diagnostic path over seeded financial position/cash evidence, with read-only investigation queries, separate intake idempotency handling, and validation that ties findings back to cited source rows.

Stage 4 (`stage_04_agentic_rag_compliance/`) adds mandate retrieval, clause-level citations, and compliance grounding. Preserve the Stage 3 separation between retrieved evidence, derived findings, and unresolved root-cause questions when adding retrieval-based context. Do not describe the current Stage 3 prototype as a live LLM ReAct agent or live MCP protocol server.
