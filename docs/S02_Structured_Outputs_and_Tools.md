# Stage 2: Structured Outputs, Deterministic Tools & Immutable Audit Ledger

**Repository:** `finops-agentic-ai-2027` **Modules:** `data/init_ledger.py` & `stage_02_structured_outputs_tools/` **Status:** Completed, Verified & Committed (`SqliteLedger` defaults to `:memory:` for tests; `data/finops_ledger.db` initialized via `data/init_ledger.py` for persistent disk runs; `AuditLogger.call_gemini_and_log` bridges `shared.gemini_client` / LLM telemetry into `audit_ledger`)

---

## 1\. Objective & Operational Context

At 05:30 AM in the institutional trading lifecycle, raw clearing reports, custodian fee feeds (`FEE_FEED`), and SWIFT settlement instructions (`MT541`) must be validated, normalized, and computed with exact numerical precision before an operations desk can reconcile a **\$4,200,000** cash deficit or a **15,000-share** equity position break.

Stage 2 establishes the deterministic reconciliation and audit core for `finops-agentic-ai-2027` by solving six concrete problems:

1. **Strict Schema Enforcement & MT541 Ingress:** How do we validate structured trade and LLM telemetry payloads via Pydantic v2 while rejecting binary floating-point inputs (`float`), forbidding unexpected fields, normalizing currency codes, validating timezone-aware ISO 8601 timestamps, and parsing locale-mismatched SWIFT MT541 tags?  
2. **Non-Destructive Settlement Reconciliation & Idempotency:** How do we preserve supplied `settlement_amount` values without overwriting them—recording `expected_settlement_amount`, `settlement_variance`, and `reconciliation_status` (`COMPUTED`, `MATCHED`, `SETTLEMENT_MISMATCH`)—and compute a deterministic SHA-256 `idempotency_key` anchored to the incoming business message identity for deduplication and cross-stage joins?  
3. **Exact Financial Arithmetic:** How do we eliminate IEEE 754 floating-point drift across gross settlement totals, foreign-exchange conversions, and basis-point deltas using `decimal.Decimal` and `ROUND_HALF_UP` quantization?  
4. **Immutable Append-Only Ledger:** How do we persist audit events in SQLite with cryptographic SHA-256 hash-chaining (`prev_hash` \-\> `entry_hash`) and database-level `BEFORE UPDATE` / `BEFORE DELETE` triggers that block tampering?  
5. **Test Isolation vs. Persistent Disk Ledger:** How do we keep `SqliteLedger` defaulting to `:memory:` for fast, isolated unit tests while initializing and querying `data/finops_ledger.db` via `data/init_ledger.py` for disk-backed truth-layer runs?  
6. **Explainable LLM Telemetry Logging:** How do we capture LLM calls in `LlmTelemetry` and `AuditLogger.call_gemini_and_log` with independent input/output YAML rates (coerced via `_coerce_yaml_rate` to avoid `float`\-to-`Decimal` precision loss), explicit `input_cost_usd` / `output_cost_usd` breakdowns, and a blended fallback (`blended_fallback`) only when YAML pricing is absent?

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
│   ├── schemas.py                       # Strict Pydantic v2 schemas, MT541 parser & idempotency keys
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

* **What to Do First (`data/init_ledger.py`):** Before running disk-backed verification scripts or `sqlite3` CLI queries against `data/finops_ledger.db`, run `python -m data.init_ledger` from the repository root to initialize the database schema, append-only triggers, `positions_and_cash` (including `idempotency_key`), and seeded `$4.2M` liquidity break records.  
* **Persistence Strategy (`:memory:` vs. `data/finops_ledger.db`):** `SqliteLedger` defaults to `:memory:` for fast, isolated unit tests without file lock contention, while `data/finops_ledger.db` (gitignored via `*.db` rules) is explicitly passed for persistent on-disk truth-layer runs and Stage 3 MCP queries.  
* **Strict Pydantic v2 Validation, MT541 Ingress & Settlement Reconciliation (`schemas.py`):** `TradeRecord` and `LlmTelemetry` forbid extra fields (`extra = "forbid"`), reject raw `float` inputs, normalize ISO 4217 currency codes, validate timezone-aware ISO 8601 `settlement_timestamp` values (stripping whitespace while preserving `Z`/`z` casing), parse SWIFT MT541 tags (`:20C:`, `:35B:`, `:36B:`, `:19A:`) with locale-aware dot/comma normalization (`parse_swift_locale_decimal`, `parse_mt541_text`, `TradeRecord.from_mt541_text`—including explicit tests for the single-comma \+ 3-digit fractional grouping behavior), and populate a deterministic SHA-256 `idempotency_key` anchored to source/business fields rather than derived reconciliation outcomes. On settlement reconciliation, `populate_settlement_and_idempotency()` computes `expected_settlement_amount` and preserves any supplied `settlement_amount`, setting `reconciliation_status` to `COMPUTED` (when omitted), `MATCHED` (when equal with `0.00` variance), or `SETTLEMENT_MISMATCH` (with signed `settlement_variance`).  
* **Deterministic `Decimal` Arithmetic (`decimal_calculator.py`):** Centralizes `parse_exact_decimal`, `quantize_money` (`ROUND_HALF_UP`), `compute_gross_settlement`, `convert_fx_exact`, and `compute_bps_delta`, guarding against floats, booleans, division by zero, invalid FX rates, and zero baselines.  
* **Append-Only Ledger & SHA-256 Chain (`sqlite_ledger.py` & `audit_logger.py`):** Links every audit entry via SHA-256 hashes, enforces database-level immutability with `BEFORE UPDATE` and `BEFORE DELETE` triggers (`prevent_audit_update`, `prevent_audit_delete`), and exposes `verify_integrity()` on `AuditLogger`. Deduplication guards are intentionally deferred to Stage 3 intake tables rather than adding a unique constraint on `audit_ledger`, preserving multi-stage event chaining.  
* **Explainable LLM Telemetry Logging (`audit_logger.py`):** `AuditLogger.log_event` surfaces `idempotency_key` at the top level of `payload_dict` when present on `TradeRecord`. `AuditLogger.call_gemini_and_log` loads independent per-model `input` and `output` USD rates from YAML via `_coerce_yaml_rate` for `model_used` (falling back to a clearly labelled `blended_fallback` rate only when YAML pricing is absent), computes `input_cost_usd` and `output_cost_usd` explicitly in `Decimal`, converts `latency_ms` via `str(...)` at the boundary, stores `pricing_source`, rate/cost breakdown, and `role_requested` in `extra`, and appends the event to `audit_ledger`.  
* **Temp-Path Parity in Seeding (`data/init_ledger.py`):** Seeds `payout` with `MT541_SAMPLE` and `settlement_timestamp`, logs `gemini-3.5-flash-lite` telemetry, mirrors `payout.idempotency_key` into `positions_and_cash`, and falls back safely when `db_path` lies outside `REPO_ROOT` (such as `pytest`'s `tmp_path`).

---

## 3\. Persistent Disk Ledger & Verification Protocol

1. **Isolated Automated Tests (`:memory:` / `tmp_path`):** `stage_02_structured_outputs_tools/tests/test_stage_02.py` runs **47 tests** covering `Decimal` helpers, `TradeRecord` validation, non-destructive settlement reconciliation (`COMPUTED`, `MATCHED`, `SETTLEMENT_MISMATCH`, rounding boundaries, zero/negative guards), idempotency-key independence from reconciliation outcomes, timezone-aware ISO 8601 parsing (including whitespace/case checks), SWIFT MT541 parsing (including explicit ambiguous single-comma grouping behavior) and re-delivery hash chaining, `CHK-0530-01` / `CHK-BAD-01` checks, append-only triggers, tampering detection, `AuditLogger.call_gemini_and_log` (primary \+ fallback telemetry), independent input/output pricing traceability (including fallback-model pricing verification), 500 synthetic trades, and end-to-end `seed_morning_crisis_ledger` verification against `tmp_path`.  
2. **Persistent Disk Ledger (`data/finops_ledger.db`):** Re-seed via `python -m data.init_ledger` after updating `data/init_ledger.py` so the on-disk `audit_ledger` and `positions_and_cash` tables reflect the latest `MT541_SAMPLE`, `settlement_timestamp`, `idempotency_key` column, and `gemini-3.5-flash-lite` seed telemetry, then confirm `(True, None)` from `verify_integrity()`.  
3. **Stage 3 Handoff Contract:** Read-only MCP tools query `positions_and_cash` and `audit_ledger` from `data/finops_ledger.db` using `idempotency_key` for correlation, treat `SETTLEMENT_MISMATCH` as an explicit exception requiring escalation rather than normal processing, and write new Stage 3 investigation calls through `AuditLogger.call_gemini_and_log` so subsequent LLM telemetry includes `role_requested` and pricing breakdowns on the same hash chain.

---

## 4\. Verification Summary

| Verification Assertion | Expected Outcome | Verified Status | Notes / Details |
| :---- | :---- | :---- | :---- |
| `stage2_pytest_suite` | `47 passed` | **Passed** | `test_stage_02.py`, including settlement reconciliation, idempotency independence, SWIFT grouping, fallback-model pricing traceability, MT541, ISO 8601 tz/case, re-delivery & end-to-end seed tests |
| `schema_validation_500_trades` | `0` validation errors across 500 synthetic trades | **Passed** | Verified via `TestBulkSyntheticTrades::test_500_synthetic_trades_validate_and_chain` |
| `hash_chain_valid` | `(True, None)` | **Passed** | Verified in `:memory:`, `tmp_path`, and disk ledger checks |
| `append_only_enforced` | `True` | **Passed** | `prevent_audit_update` & `prevent_audit_delete` active |
| `gemini_telemetry_logged` | `True` | **Passed** | `call_gemini_and_log` primary, fallback & distinct input/output rate traceability (including fallback model rates) verified; re-seed `data/finops_ledger.db` to refresh disk baseline to `gemini-3.5-flash-lite` |

---

## 5\. Quick Commands (PowerShell)

1. **Run Stage 2 unit & integration tests (isolated `:memory:` / `tmp_path`):**

```
python -m pytest stage_02_structured_outputs_tools/tests/test_stage_02.py -v
```

2. **Initialize / refresh the disk ledger (`data/finops_ledger.db`):**

```
python -m data.init_ledger
```

3. **Verify disk ledger SHA-256 hash-chain integrity:**

```
python -c "from stage_02_structured_outputs_tools import AuditLogger, SqliteLedger; logger = AuditLogger(SqliteLedger('data/finops_ledger.db')); print(logger.verify_integrity())"
```

4. **Inspect tables and audit entries via `sqlite3` CLI:**

```
sqlite3 data/finops_ledger.db ".tables" ".headers on" ".mode box" "SELECT id, created_at_utc, event_type FROM audit_ledger ORDER BY id;"
```

---

## 6\. Handoff to Stage 3

Stage 2 guarantees that all structured payloads, SWIFT MT541 intake records, non-destructive settlement reconciliation states, source-anchored idempotency keys, monetary calculations, explainable LLM call telemetry, and audit entries in `data/finops_ledger.db` are type-safe, exact in `decimal.Decimal`, and cryptographically chained. In **Stage 3 (`stage_03_investigating_breaks_mcp/`)**, bounded investigation loops, intake deduplication guards, explicit `SETTLEMENT_MISMATCH` exception handling, and read-only Model Context Protocol (MCP) queries will inspect `data/finops_ledger.db` and custodian fixtures to diagnose operational breaks—such as the **\$4,200,000** cash deficit and **15,000-share** equity position break—within strict step and safety guardrails.