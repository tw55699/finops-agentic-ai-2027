# Stage 3: Bounded Investigations, Read-Only Tools & Evidence Validation

**Repository:** `finops-agentic-ai-2027` \| **Module:** `stage_03_investigating_breaks_mcp/` \| **Status:** Completed (Deterministic Bounded Harness — Hardened & Integration-Tested)

---

## 1. Objective & Operational Context

At 05:30 AM in the institutional reconciliation lifecycle, the operations desk must investigate a **$4,200,000 cash deficit** and a **15,000-share equity position break** using the Stage 2 SQLite truth layer (`data/finops_ledger.db`).

Stage 3 establishes a bounded investigation harness with read-only MCP-style database tools. It addresses six operational requirements:

1. **Read-Only Investigation Access:** How can the investigation query `positions_and_cash` and `audit_ledger` without allowing writes, DDL, or database attachment?
2. **Bounded Execution:** How can investigation steps and execution time be limited to prevent runaway loops and excessive resource consumption?
3. **Evidence-Grounded Findings:** How can cash and quantity breaks be reported separately, with evidence IDs and reconciliation arithmetic validated against the underlying position records?
4. **Audit-Chain Parity:** How can Stage 3 independently verify the Stage 2 SHA-256 audit chain using the same canonical hash calculation?
5. **Intake Deduplication & Retry Control:** How can repeated business messages be suppressed and exception retries capped without modifying Stage 2's append-only audit ledger?
6. **Failure Handling:** How can malformed numeric data, tool errors, planner exceptions, and timeouts be surfaced without silently changing financial values or crashing the investigation loop?

**Implementation boundary:** Stage 3 currently provides a deterministic bounded planner and MCP-style Python tool interface. It is not yet an LLM-driven ReAct planner or a demonstrated live MCP protocol transport server. Custom planners can be injected through `PlannerFn`; live LLM planning is deferred.

---

## 2. Stage 3 Architecture & Code Components

```text
finops-agentic-ai-2027/
├── data/
│   └── finops_ledger.db                 # Stage 2 SQLite truth layer
├── stage_02_structured_outputs_tools/
│   ├── audit_logger.py
│   └── sqlite_ledger.py
└── stage_03_investigating_breaks_mcp/
    ├── __init__.py
    ├── schemas.py                       # Pydantic v2 contracts and report models
    ├── mcp_server.py                    # Read-only queries, audit verification & intake controls
    ├── tool_registry.py                 # Allow-listed tool dispatch, validation & timeouts
    ├── bounded_loop_agent.py             # Step/deadline-bounded investigation and evidence checks
    └── tests/
        └── test_stage_03.py             # Stage 3 integration and regression suite
```

### Key Engineering Decisions

* **Read-Only Database Boundary (`mcp_server.py`):** `_open_read_only()` opens SQLite with URI `mode=ro`, enables `PRAGMA query_only = ON`, and installs an authorizer that permits read/select/function actions while denying writes, DDL, and `ATTACH`. Investigation tools expose narrow query operations rather than unrestricted SQL execution.
* **Intake Deduplication & Retry Control (`mcp_server.py`):** `stage3_intake_messages` uses a separate `mode=rw` connection to track `NEW_ARRIVAL` and `DUPLICATE_SUPPRESSED` decisions. `EXCEPTION` retries are capped using `max_exception_retries` and `arrival_count`. These intake operations do not mutate Stage 2's `audit_ledger`.
* **Stage 2 Schema & Audit-Chain Parity (`mcp_server.py`):** `get_positions_and_cash()` and `get_break_summary()` query the existing `positions_and_cash` fields. `_compute_entry_hash()` uses `created_at_utc`, `event_type`, `payload_json`, and `prev_hash`, with sorted keys and compact JSON separators, matching Stage 2's `SqliteLedger.compute_entry_hash()`.
* **Audit Verification Scope (`mcp_server.py`):** `verify_audit_chain()` checks the genesis hash, consecutive links, and entry hashes. Its result reports `entries_checked`, `total_entries_in_ledger`, `truncated`, `complete_chain_checked`, and `verification_scope` (`full` or `partial_limit`) so a limited verification is not represented as a full-chain check.
* **Bounded Tool Dispatch (`tool_registry.py`):** The registry exposes allow-listed read-only tools, validates arguments against typed schemas, handles malformed arguments and tool errors, applies per-tool timeouts, and caches repeated tool calls.
* **Bounded Investigation Loop (`bounded_loop_agent.py`):** `LoopConfig` applies a maximum step count, wall-clock deadline, planner timeout, and repeated-tool-call limit. The default planner emits separate cash and quantity findings from the collected tool outputs.
* **Evidence & Reconciliation Validation (`bounded_loop_agent.py`):** Findings must cite collected position/break evidence, identify an explicit `cash` or `quantity` break type, and satisfy `variance = actual_amount - expected_amount` against the corresponding database columns. Audit-only citations and mismatched evidence types are rejected. Malformed finding values are handled without crashing the loop.
* **Planner Timeout Boundary (`bounded_loop_agent.py`):** Planner execution uses a bounded future and returns a structured timeout/error result. Python cannot forcibly terminate a thread that is already running; repeated hangs can leave background threads until process exit. A process boundary or client-enforced network timeout is required before connecting untrusted or live LLM planners.

---

## 3. Investigation & Verification Protocol

1. **Initialize the Stage 2 Truth Layer:** Run `python -m data.init_ledger` from the repository root when the disk database needs to be created or refreshed.
2. **Query Reconciliation Evidence:** Use the read-only tools to retrieve the break summary, positions and cash records, and audit-chain status from `data/finops_ledger.db`.
3. **Run the Bounded Investigation:** The default planner produces separate findings for non-zero variances, including:
   * `BRK-CASH-001`: expected `4200000.00`, actual `0.00`, variance `-4200000.00`.
   * `BRK-QTY-002`: expected `15000`, actual `0`, variance `-15000`.
4. **Validate Findings:** Confirm that each finding cites relevant position evidence, uses the correct break type, and reconciles exactly to the underlying expected and observed values.
5. **Verify Audit Integrity & Scope:** Check the Stage 2 hash chain and inspect `complete_chain_checked` and `verification_scope` before treating the result as a full-ledger verification.
6. **Exercise Failure Paths:** Verify missing-database handling, read-only enforcement, malformed numeric data, tool/planner timeouts, retry caps, and insufficient-evidence outcomes.

The synthetic break values are investigation inputs. They do not, by themselves, establish a real-world operational root cause.

---

## 4. Verification Summary

| Verification Assertion | Expected Outcome | Verified Status | Notes / Details |
| :---- | :---- | :---- | :---- |
| `missing_database_handling` | Missing database raises an error | **Passed** | Missing DB condition is surfaced |
| `read_only_enforcement` | Writes, DDL, and `ATTACH` are blocked | **Passed** | SQLite read-only mode, query-only setting, and authorizer |
| `query_parity` | MCP-style and direct queries return consistent results | **Passed** | Position and break-summary parity |
| `break_finding_validation` | Cash and quantity findings are separate and evidence-grounded | **Passed** | Wrong break type, audit-only evidence, and invalid variance are rejected |
| `audit_chain_verification` | Stage 2 hash-chain integrity and verification scope are reported | **Passed** | Genesis/link/hash checks and partial-limit reporting |
| `intake_retry_controls` | Duplicate messages are suppressed and exception retries are capped | **Passed** | Stage 3 intake table; Stage 2 audit ledger remains append-only |
| `timeout_and_error_handling` | Tool/planner failures return structured outcomes | **Passed** | Tool timeout, planner timeout, and malformed arguments covered |
| `numeric_parse_errors` | Invalid numeric data is surfaced, not silently zeroed | **Passed** | Parse errors are returned in the break summary |
| `insufficient_evidence` | Findings are not accepted without supporting position evidence | **Passed** | Empty position evidence produces an insufficient-evidence outcome |

---

## 5. Quick Commands (PowerShell)

1. **Initialize / refresh the disk ledger (`data/finops_ledger.db`):**

```powershell
python -m data.init_ledger
```

2. **Run the Stage 3 test suite:**

```powershell
python -m pytest stage_03_investigating_breaks_mcp/tests/test_stage_03.py -v
```

---

## 6. Handoff to Stage 4

Stage 3 adds bounded investigation execution, read-only access to the Stage 2 SQLite truth layer, intake deduplication and retry controls, audit-chain verification, and evidence-validated break findings.

In **Stage 4 (`stage_04_agentic_rag_compliance/`)**, the investigation workflow can be extended with hybrid mandate retrieval, clause-level citations, and compliance grounding. The current Stage 3 implementation remains deterministic; live LLM-driven planning and MCP protocol transport are not claimed as completed capabilities.
