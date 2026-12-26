# Stage 3: Bounded Investigations, Read-Only Tools & Evidence Validation

**Repository:** `finops-agentic-ai-2027` | **Module:** `stage_03_investigating_breaks_mcp/` | **Status:** Completed — Deterministic Bounded Investigation Prototype

---

## 1. Objective & Operational Context

At 05:30 AM in the institutional reconciliation lifecycle, the operations desk must investigate a **$4,200,000 cash deficit** and a **15,000-share equity position break** using the Stage 2 SQLite truth layer (`data/finops_ledger.db`).

Stage 3 establishes a bounded investigation harness with read-only MCP-style database tools. It addresses six operational requirements:

1. **Read-Only Investigation Access:** Query `positions_and_cash` and `audit_ledger` without allowing writes, DDL, or database attachment.
2. **Bounded Execution:** Limit investigation steps (6-step cap via `max_steps=6`) and execution time.
3. **Evidence-Grounded Findings:** Report cash and quantity breaks separately, with evidence IDs and reconciliation arithmetic validated against position records.
4. **Audit-Chain Parity:** Independently verify the Stage 2 SHA-256 audit chain using the same canonical hash calculation.
5. **Intake Deduplication & Retry Control:** Suppress repeated business messages and cap exception retries without modifying Stage 2's append-only audit ledger.
6. **Failure Handling:** Surface malformed numeric data, tool errors, planner exceptions, and timeouts without silently changing financial values or crashing the investigation loop.

**Implementation boundary:** The completed implementation is a deterministic bounded planner and MCP-style Python tool interface. It is not an LLM-driven ReAct planner and does not demonstrate a live MCP protocol transport server. Custom planners can be injected through `PlannerFn`; live LLM planning and protocol transport remain future integration work.

---

## 2. Architecture & Code Components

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
    ├── bounded_loop_agent.py            # Step/deadline-bounded investigation and evidence checks
    └── tests/
        └── test_stage_03.py             # Stage 3 integration and regression suite
```

### Key Engineering Decisions

- **Read-only database boundary (`mcp_server.py`):** `_open_read_only()` opens SQLite with URI `mode=ro`, enables `PRAGMA query_only = ON`, and installs an authorizer that denies writes, DDL, and `ATTACH`. Investigation tools expose narrow query operations rather than unrestricted SQL execution.
- **Intake deduplication and retry control (`mcp_server.py`):** `stage3_intake_messages` uses a separate read/write connection to track `NEW_ARRIVAL` and `DUPLICATE_SUPPRESSED` decisions. `EXCEPTION` retries are capped using `max_exception_retries` and `arrival_count`. These intake operations do not mutate Stage 2's `audit_ledger`.
- **Stage 2 schema and audit-chain parity (`mcp_server.py`):** `get_positions_and_cash()` and `get_break_summary()` query the existing `positions_and_cash` fields. `_compute_entry_hash()` uses `created_at_utc`, `event_type`, `payload_json`, and `prev_hash`, with sorted keys and compact JSON separators, matching Stage 2's `SqliteLedger.compute_entry_hash()`.
- **Audit verification scope (`mcp_server.py`):** `verify_audit_chain()` checks the genesis hash, consecutive links, and entry hashes. Its result reports `entries_checked`, `total_entries_in_ledger`, `truncated`, `complete_chain_checked`, and `verification_scope` (`full` or `partial_limit`).
- **Bounded tool dispatch (`tool_registry.py`):** The registry exposes allow-listed read-only tools, validates arguments against typed schemas, handles malformed arguments and tool errors, applies per-tool timeouts, and caches repeated tool calls.
- **Bounded investigation loop (`bounded_loop_agent.py`):** `LoopConfig` enforces a six-step cap (`max_steps=6`), wall-clock deadline, planner timeout, and repeated-tool-call limit. The default planner emits separate cash and quantity findings from collected tool outputs.
- **Evidence and reconciliation validation (`bounded_loop_agent.py`):** Findings must cite collected position/break evidence, identify an explicit `cash` or `quantity` break type, and satisfy `variance = actual_amount - expected_amount` against the corresponding database columns. Audit-only citations and mismatched evidence types are rejected. Final `BreakFinding(...)` construction is wrapped in a `try...except (ValidationError, TypeError, ValueError)` boundary so malformed field types are skipped cleanly without crashing the loop.
- **Thread-based timeout limitation (`bounded_loop_agent.py` & `tool_registry.py`):** Both the planner and tool registry rely on thread-based timeouts. Cancelling a future does not forcibly terminate a thread that is already running; repeated hangs can leave background threads active until process exit. Production deployments with untrusted planners or slow external I/O require process isolation or enforceable client/network timeouts.

---

## 3. Investigation & Verification Protocol

1. Ensure the Stage 2 truth-layer database exists and contains the intended fixture data. Do not run the ledger initializer against an existing database unless its behaviour is known to preserve or intentionally replace that data.
2. Query the break summary, positions and cash records, and audit-chain status through the read-only tools.
3. Run the bounded investigation. The default planner produces separate findings for non-zero variances:
   - `BRK-CASH-001`: expected `4200000.00`, actual `0.00`, variance `-4200000.00`.
   - `BRK-QTY-002`: expected `15000`, actual `0`, variance `-15000`.
4. Validate that each finding cites relevant position evidence, uses the correct break type, and reconciles exactly to the underlying expected and observed values.
5. Verify audit integrity and inspect `complete_chain_checked` and `verification_scope` before treating the result as a full-ledger verification.
6. Exercise missing-database handling, read-only enforcement, malformed numeric data, tool/planner timeouts, retry caps, and insufficient-evidence outcomes.

The synthetic break values are investigation inputs. They do not, by themselves, establish a real-world operational root cause.

---

## 4. Verification Summary

The Stage 3 regression suite was run locally on Windows:

**13 passed in 1.63s — Python 3.13.17, pytest 9.2.0.**

Command:

```powershell
python -m pytest stage_03_investigating_breaks_mcp/tests/test_stage_03.py -v
```

The 13 tests cover missing-database handling, read-only enforcement, query parity, separate cash and quantity findings, insufficient evidence, audit-chain scope and tamper detection, intake deduplication and retry caps, malformed tool arguments, tool and planner timeouts, planner exceptions and invalid returns, evidence validation, and numeric parse-error handling.

This is a locally supplied test result; no GitHub Actions result is asserted here.

---

## 5. Handoff to Stage 4

Stage 3 delivers a deterministic bounded investigation prototype, read-only access to the Stage 2 SQLite truth layer, intake deduplication and retry controls, audit-chain verification, and evidence-validated break findings.

Stage 4 can extend the workflow with hybrid mandate retrieval, clause-level citations, and compliance grounding. Live LLM-driven planning and MCP protocol transport remain separate future integration tasks.
