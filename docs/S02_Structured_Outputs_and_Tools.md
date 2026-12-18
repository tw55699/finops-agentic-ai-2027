# Stage 2: Structured Outputs, Deterministic Tools & Immutable Audit Ledger

**Repository:** `finops-agentic-ai-2027` **Modules:** `data/init_ledger.py` & `stage_02_structured_outputs_tools/` **Status:** Completed, Verified & Committed (`SqliteLedger` defaults to `:memory:` for tests; `data/finops_ledger.db` initialized via `data/init_ledger.py` for persistent disk runs; `AuditLogger.call_gemini_and_log` bridges `shared.llm_client.call_gemini_resilient` into `audit_ledger`)

---

## 1\. Objective & Operational Context

At 05:30 AM in the institutional trading lifecycle, raw clearing reports, custodian fee feeds (`FEE_FEED`), and SWIFT settlement instructions (`MT541`) must be validated, normalized, and computed with exact numerical precision before an operations desk can reconcile a **\$4,200,000** cash deficit or a **15,000-share** equity position break.

Stage 2 establishes the deterministic reconciliation and audit core for `finops-agentic-ai-2027` by solving five concrete problems:

1. **Strict Schema Enforcement:** How do we validate structured trade and LLM telemetry payloads via Pydantic v2 while rejecting binary floating-point inputs (`float`), forbidding unexpected fields, and normalizing currency codes?  
2. **Exact Financial Arithmetic:** How do we eliminate IEEE 754 floating-point drift across gross settlement totals, foreign-exchange conversions, and basis-point deltas using `decimal.Decimal` and `ROUND_HALF_UP` quantization?  
3. **Immutable Append-Only Ledger:** How do we persist audit events in SQLite with cryptographic SHA-256 hash-chaining (`previous_hash` \-\> `entry_hash`) and database-level `BEFORE UPDATE` / `BEFORE DELETE` triggers that block tampering?  
4. **Test Isolation vs. Persistent Disk Ledger:** How do we keep `SqliteLedger` defaulting to `:memory:` for fast, isolated unit tests while initializing and querying `data/finops_ledger.db` via `data/init_ledger.py` for disk-backed truth-layer runs?  
5. **Unified LLM Telemetry Logging:** How do we bridge routed LLM calls (`shared.llm_client.call_gemini_resilient`) into `AuditLogger` (`call_gemini_and_log`) so every call—including fallback model execution—is captured in `LlmTelemetry` and persisted in the hash-chained SQLite ledger?

---

## 2\. Stage 2 Architecture & Code Components

```
finops-agentic-ai-2027/
├── .gitignore
├── README.md
├── requirements.txt
├── config/
│   └── model_routing.yaml
├── data/
│   ├── finops_ledger.db                 # Persistent SQLite ledger (gitignored)
│   ├── init_ledger.py                   # Initializes schema, triggers & seeded $4.2M break data
│   ├── synthetic_trades.py
│   ├── sample_mandates/
│   │   ├── institutional_growth_mandate.md
│   │   └── global_macro_liquidity_mandate.md
│   └── raw_custodian_feeds/
│       ├── swift_mt940_sample.txt
│       └── broker_statement_corrupt.csv
├── docs/
│   ├── S00_6_Stage_Master_Plan.md
│   ├── S00_Setup_and_Configuration_Guide.md
│   ├── S01_LLMs_and_Tokens.md
│   └── S02_Structured_Outputs_and_Tools.md
├── shared/
│   ├── __init__.py
│   ├── gemini_client.py
│   ├── llm_client.py
│   ├── routing.py
│   └── tests/
│       ├── test_gemini_client.py
│       ├── test_llm_client.py
│       └── test_routing.py
├── stage_01_llms_and_tokens/
│   ├── __init__.py
│   ├── benchmark_models.py
│   ├── fee_parser_zero_shot.py
│   ├── temperature_benchmarks.py
│   ├── token_counter.py
│   ├── results/                         # Benchmark JSON runs (gitignored)
│   └── tests/
│       └── test_stage_01.py
├── stage_02_structured_outputs_tools/
│   ├── __init__.py
│   ├── schemas.py                       # Strict Pydantic v2 schemas (TradeRecord, LlmTelemetry)
│   ├── decimal_calculator.py            # Exact Decimal arithmetic & ROUND_HALF_UP helpers
│   ├── sqlite_ledger.py                 # Append-only SQLite store, SHA-256 chain & immutability triggers
│   ├── audit_logger.py                  # AuditLogger service, call_gemini_and_log & hash-chain verification
│   └── tests/
│       └── test_stage_02.py             # Consolidated Stage 2 unit & integration suite
├── stage_03_investigating_breaks_mcp/   # Next active stage
├── stage_04_agentic_rag_compliance/
├── stage_05_multi_agent_desk_a2a/
└── stage_06_evals_guardrails_api/
```

### Key Engineering Decisions

* **What to Do First (`data/init_ledger.py`):** Before running disk-backed verification scripts or `sqlite3` CLI queries against `data/finops_ledger.db`, run `python -m data.init_ledger` from the repository root to initialize the database schema, append-only triggers, and seeded `$4.2M` liquidity break records.  
* **Persistence Strategy (`:memory:` vs. `data/finops_ledger.db`):** `SqliteLedger` defaults to `:memory:` for fast, isolated unit tests without file lock contention, while `data/finops_ledger.db` (gitignored via `*.db` rules) is explicitly passed for persistent on-disk truth-layer runs and Stage 3 MCP queries.  
* **Strict Pydantic v2 Validation (`schemas.py`):** `TradeRecord` and `LlmTelemetry` forbid extra fields (`extra = "forbid"`), reject raw `float` inputs, normalize ISO currency codes, and compute exact derived settlement and token/cost totals.  
* **Deterministic `Decimal` Arithmetic (`decimal_calculator.py`):** Centralizes `parse_exact_decimal`, `quantize_money` (`ROUND_HALF_UP`), `compute_gross_settlement`, `convert_fx_exact`, and `compute_bps_delta`, guarding against floats, booleans, division by zero, invalid FX rates, and zero baselines.  
* **Append-Only Ledger & SHA-256 Chain (`sqlite_ledger.py` & `audit_logger.py`):** Links every audit entry via SHA-256 hashes, enforces database-level immutability with `BEFORE UPDATE` and `BEFORE DELETE` triggers (`prevent_audit_update`, `prevent_audit_delete`), and exposes `verify_integrity()` on `AuditLogger`.  
* **Routed LLM Telemetry Bridge (`audit_logger.py`):** `AuditLogger.call_gemini_and_log` calls `shared.llm_client.call_gemini_resilient`, adapts the response telemetry into `LlmTelemetry` using exact `Decimal` parsing (converting `latency_ms` via `str(...)` at the boundary), stores `role_requested` and raw cost metadata in `extra`, and appends the event to `audit_ledger`.

---

## 3\. Persistent Disk Ledger & Verification Protocol

1. **Isolated Automated Tests (`:memory:` / `tmp_path`):** `stage_02_structured_outputs_tools/tests/test_stage_02.py` exercises `CHK-0530-01` (valid trade), `CHK-BAD-01` (float rejection), append-only triggers, tampering detection, and `AuditLogger.call_gemini_and_log` (primary \+ fallback telemetry) without mutating `data/finops_ledger.db`.  
2. **Persistent Disk Ledger (`data/finops_ledger.db`):** Contains two tables (`audit_ledger`, `positions_and_cash`) and 5 chained rows verified with `(True, None)`:  
   * `id=1` (`2026-12-17T05:30:00+00:00`) — `MORNING_INGEST_STARTED` (`prev_12`: `000000000000`, `hash_12`: `0cdfd65efee0`)  
   * `id=2` (`2026-12-17T05:30:05+00:00`) — `UNRECORDED_SETTLEMENT_PAYOUT` (`prev_12`: `0cdfd65efee0`, `hash_12`: `b227a3edee7f`)  
   * `id=3` (`2026-12-17T05:30:10+00:00`) — `ANOMALOUS_BORROW_FEE_DETECTED` (`prev_12`: `b227a3edee7f`, `hash_12`: `57002b593194`, legacy seed baseline telemetry: `gemini` / `gemini-2.5-flash`, `502` tokens, `0.000353` USD, `role_requested`: null/empty)  
   * `id=4` (`2026-12-17T17:51:49.320960+00:00`) — `STAGE2_CHECK_TRADE` (`prev_12`: `57002b593194`, `hash_12`: `c3650f786742`, corresponds to the `CHK-0530-01` check run)  
   * `id=5` (`2026-12-17T17:51:49.328078+00:00`) — `SCHEMA_VALIDATION_FAILED` (`prev_12`: `c3650f786742`, `hash_12`: `64564fbbf694`, corresponds to the `CHK-BAD-01` rejection check run)  
3. **Stage 3 Handoff Contract:** Read-only MCP tools query `positions_and_cash` and `audit_ledger` from `data/finops_ledger.db`, while new Stage 3 investigation calls write through `AuditLogger.call_gemini_and_log` so subsequent LLM telemetry includes `role_requested` on the same hash chain.

---

## 4\. Verification Summary

| Verification Assertion | Expected Outcome | Verified Status | Notes / Details |
| :--- | :--- | :--- | :--- |
| `disk_tables_present` | `audit_ledger`, `positions_and_cash` | **Passed** | Confirmed via `sqlite3 .tables` |
| `stage2_check_trade_logged` | `True` | **Passed** | `id=4` (`STAGE2_CHECK_TRADE`, `hash_12`: `c3650f786742`) |
| `schema_validation_failed_logged` | `True` | **Passed** | `id=5` (`SCHEMA_VALIDATION_FAILED`, `hash_12`: `64564fbbf694`) |
| `hash_chain_valid` | `True` | **Passed** | `verify_integrity()` returned `(True, None)` across 5 rows |
| `append_only_enforced` | `True` | **Passed** | `prevent_audit_update` & `prevent_audit_delete` active |
| `gemini_telemetry_logged` | `True` | **Passed** | `id=3` on disk (`gemini-2.5-flash`, 502 tok); `call_gemini_and_log` verified in tests |
| `schema_validation_500_trades` | `0` validation errors across 500 synthetic trades | **Passed** | Verified via `TestBulkSyntheticTrades::test_500_synthetic_trades_validate_and_chain` (`CHK-0530-01` & `CHK-BAD-01` also covered) |

---

## 5\. Quick Commands (PowerShell)

1. **Run Stage 2 unit & integration tests (isolated `:memory:` / `tmp_path`):**

```sh
python -m pytest stage_02_structured_outputs_tools/tests/test_stage_02.py -v
```

2. **Initialize the disk ledger first (`data/finops_ledger.db`):**

```sh
python -m data.init_ledger
```

3. **Verify disk ledger SHA-256 hash-chain integrity:**

```sh
python -c "from stage_02_structured_outputs_tools import AuditLogger, SqliteLedger; logger = AuditLogger(SqliteLedger('data/finops_ledger.db')); print(logger.verify_integrity())"
```

4. **Inspect tables and audit entries via `sqlite3` CLI:**

```sh
sqlite3 data/finops_ledger.db ".tables" ".headers on" ".mode box" "SELECT id, created_at_utc, event_type FROM audit_ledger ORDER BY id;"
```

---

## 6\. Handoff to Stage 3

Stage 2 guarantees that all structured payloads, monetary calculations, LLM call telemetry, and audit entries in `data/finops_ledger.db` are type-safe, exact in `decimal.Decimal`, and cryptographically chained. In **Stage 3 (`stage_03_investigating_breaks_mcp/`)**, bounded investigation loops and read-only Model Context Protocol (MCP) queries will inspect `data/finops_ledger.db` and custodian fixtures to diagnose operational breaks—such as the **\$4,200,000** cash deficit and **15,000-share** equity position break—within strict step and safety guardrails.