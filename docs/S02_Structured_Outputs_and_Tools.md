# Stage 2: Structured Outputs, Deterministic Tools & Immutable Audit Ledger

**Repository:** `finops-agentic-ai-2027` \| **Modules:** `data/init_ledger.py`, `stage_02_structured_outputs_tools/` \| **Status:** Verified (50 tests passing in isolated runs; disk ledger initialized via `data/init_ledger.py`)

---

## 1\. Objective

Stage 2 establishes the deterministic reconciliation and audit core for `finops-agentic-ai-2027` before Stage 3 investigation loops run. Raw clearing reports, custodian fee feeds (`FEE_FEED`), and SWIFT settlement messages (`MT541`) are validated into strict schemas, reconciled without mutating source values, priced with explainable LLM telemetry, and appended to a hash-chained SQLite ledger.

## 2\. Architecture

```
finops-agentic-ai-2027/
├── config/model_routing.yaml
├── data/
│   ├── finops_ledger.db                 # Persistent SQLite ledger (gitignored)
│   ├── init_ledger.py                   # Schema, triggers & seeded $4.2M break data
│   └── raw_custodian_feeds/
├── docs/
│   └── S02_Structured_Outputs_and_Tools.md
├── shared/
│   ├── gemini_client.py
│   ├── llm_client.py
│   └── routing.py
├── stage_02_structured_outputs_tools/
│   ├── schemas.py                       # TradeRecord, LlmTelemetry & MT541 parser
│   ├── decimal_calculator.py            # Exact Decimal math & ROUND_HALF_UP
│   ├── sqlite_ledger.py                 # Append-only store & SHA-256 chain
│   ├── audit_logger.py                  # AuditLogger & call_gemini_and_log
│   └── tests/test_stage_02.py
└── stage_03_investigating_breaks_mcp/
```

## 3\. Engineering Decisions

* **Exact `Decimal` arithmetic:** `decimal_calculator.py` and Pydantic v2 validators reject raw `float`s and booleans, preventing IEEE 754 drift across settlements, FX conversions, and basis-point deltas.  
* **Non-destructive settlement reconciliation:** `TradeRecord` preserves any supplied `settlement_amount` while recording `expected_settlement_amount`, signed `settlement_variance`, and `reconciliation_status` (`COMPUTED`, `MATCHED`, `SETTLEMENT_MISMATCH`).  
* **Source-anchored idempotency:** `idempotency_key` hashes the incoming business message identity and source amounts—not derived reconciliation status or variance—so re-deliveries correlate across stages.  
* **SWIFT locale policy:** `parse_swift_locale_decimal` normalizes mixed dot/comma formats and prefers US thousands grouping for an ambiguous single comma with 3 digits (`"1,234"` -> `Decimal("1234")`), treating 1–2 trailing comma digits as decimal separators.  
* **Append-only hash-chained ledger:** `SqliteLedger` and `AuditLogger` enforce SHA-256 `prev_hash` \-\> `entry_hash` chaining and SQLite `BEFORE UPDATE` / `BEFORE DELETE` triggers; deduplication is deferred to Stage 3 intake tables.  
* **Explainable LLM telemetry:** `AuditLogger.call_gemini_and_log` captures per-model input and output USD rates from config for `model_used` (preserving independent cost breakdowns and falling back to a labelled `blended_fallback` only when pricing is absent).

## 4\. Verification

| Check | Result | Scope |
| :---- | :---- | :---- |
| `test_stage_02.py` | **50 passed** | Decimal guards, reconciliation states, idempotency independence, SWIFT grouping, primary/fallback telemetry, 500 synthetic trades, `tmp_path` seed |
| Hash-chain integrity | `(True, None)` | `:memory:`, `tmp_path`, and disk ledger verification |
| Immutability triggers | Enforced | `prevent_audit_update` and `prevent_audit_delete` active |

## 5\. Quick Commands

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
python -c "from stage_02_structured_outputs_tools import AuditLogger, SqliteLedger; print(AuditLogger(SqliteLedger('data/finops_ledger.db')).verify_integrity())"
```

4. **Inspect tables and audit entries via `sqlite3` CLI:**

```
sqlite3 data/finops_ledger.db ".tables" ".headers on" ".mode box" "SELECT id, created_at_utc, event_type FROM audit_ledger ORDER BY id;"
```

## 6\. Stage 3 Handoff

Stage 3 (`stage_03_investigating_breaks_mcp/`) reads `data/finops_ledger.db` through read-only MCP queries correlated by `idempotency_key`, routes `SETTLEMENT_MISMATCH` records into exception/escalation handling rather than normal processing, and logs new LLM calls through `AuditLogger.call_gemini_and_log` on the same hash chain.