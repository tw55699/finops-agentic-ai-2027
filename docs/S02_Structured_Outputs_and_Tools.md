# **Stage 2: Structured Outputs, Deterministic Tools & Immutable Audit Ledger**

S02\_Structured\_Outputs\_and\_Tools.md • Technical Specification & Implementation Guide

# **1\. Overview & Objective**

Stage 2 establishes the deterministic core of the financial operations pipeline. It bridges the transition from raw, probabilistic LLM text parsing (Stage 1\) to bounded, autonomous multi-step investigations (Stage 3).

* **Core Problem Solved:** Eliminates IEEE 754 floating-point drift, unvalidated LLM JSON outputs, and mutable database records during trade lifecycle reconciliation.  
* **Architecture Strategy:** Guarantees absolute type correctness and mathematical precision while maintaining a mathematically provable, cryptographic chain of custody for all system decisions and rejections.  
* **Lifecycle Status:** Completed, Verified, and Committed.

# **2\. Implemented Architecture (`stage_02_structured_outputs_tools/`)**

The directory structure separates validation schemas, arithmetic operations, database storage engine, and high-level audit services.

```
stage_02_structured_outputs_tools/
├── __init__.py
├── schemas.py
├── decimal_calculator.py
├── sqlite_ledger.py
├── audit_logger.py
└── tests/
    └── test_stage_02.py
```

## **Module Breakdown**

* `schemas.py`: Implements strict Pydantic v2 schemas (`TradeRecord`, `LlmTelemetry`).  
  * Enforces exact types across all fields and explicitly rejects binary floating-point numbers (`float`) to avoid precision losses.  
  * Forbids extraneous fields (`extra = "forbid"`).  
  * Automatically normalizes ISO currency identifiers and strings.  
  * Provides derived properties for exact settlement amounts and total LLM token/cost allocations.  
* `decimal_calculator.py`: Implements deterministic `decimal.Decimal` computation helpers.  
  * Functions: `parse_exact_decimal`, `quantize_money` (`ROUND_HALF_UP`), `compute_gross_settlement`, `convert_fx_exact`, and `compute_bps_delta`.  
  * Defensively guards against float inputs, booleans, division by zero, non-positive FX rates, and zero-baseline operations.  
* `sqlite_ledger.py`: Implements `SqliteLedger`, an append-only persistence layer.  
  * Links consecutive rows via cryptographic SHA-256 hash-chaining (`previous_hash` pointing to predecessor row).  
  * Enforces database-level immutability using SQLite triggers (`BEFORE UPDATE` and `BEFORE DELETE`, including `prevent_audit_update` and `prevent_audit_delete`) to prevent modification or pruning of records.  
* `audit_logger.py`: High-level operations manager (`AuditLogger`) wrapping `SqliteLedger`.  
  * Handles structured logging for validated trade ingestions, malformed schema rejection events, and model telemetry spans.  
  * Exposes `verify_integrity()` to recompute and validate the cryptographic hash chain sequentially across the ledger.  
* `tests/test_stage_02.py`: Consolidated test suite.  
  * Executes exhaustive unit and integration tests across calculator functions, strict schema constraints, trigger protections, and ledger validation routines.  
  * Runs isolated instances against `:memory:` and temporary directory database paths.

# **3\. Persistence Strategy: `:memory:` vs. `data/finops_ledger.db`**

The architecture enforces a strict boundary between automated test execution and persistent state storage:

* **In-Memory Ledger (`:memory:`):** Configured as the default parameter across constructor definitions (`SqliteLedger(db_path=":memory:")`). Guarantees sub-second unit test execution, complete test isolation, and avoids file lock contention in concurrent test runners.  
* **Disk Ledger (`data/finops_ledger.db`):** Explicitly specified for persistent truth-layer environments, manual SQLite CLI audits, and Stage 3 Model Context Protocol (MCP) tool execution.  
* **Repository Hygiene:** All local operational database artifacts (`*.db`, `*.db-journal`, `*.db-wal`) and runtime benchmark traces are strictly ignored via root `.gitignore` rules to keep the source tree pristine.

# **4\. Verification Results & Seeded Scenario**

The persistent ledger (`data/finops_ledger.db`) was initialized with the canonical \$4.2M liquidity break dataset, establishing the audit baseline for downstream reconciliation.

## **Seeded Transaction Log**

* **Valid Trade Execution (`CHK-0530-01`):** Quantized settlement ingested and recorded. Generated SHA-256 entry hash:  
  `c3650f786742ba6c49445f2730500077afa9ff552c4450369cab3e0505a42733`  
* **Schema Validation Failure (`CHK-BAD-01`):** Malformed payload containing raw IEEE float quantity intercepted and rejected before execution. Rejection logged with full event payload.

## **Audit Integrity Summary**

| Verification Assertion | Status | Detail / Output |
| :---- | :---- | :---- |
| `valid_trade_logged` | **True** | Valid trade successfully stored and indexed |
| `invalid_trade_rejected` | **True** | Schema correctly intercepted float quantity |
| `hash_chain_valid` | **True** | `hash_chain_reason: None` (Cryptographically intact) |
| `append_only_enforced` | **True** | SQLite `ABORT` triggers active on `UPDATE`/`DELETE` |

# **5\. Quick Commands (PowerShell)**

## **Execute Test Suite**

```
python -m pytest stage_02_structured_outputs_tools/tests/test_stage_02.py -v
```

## **Validate Disk Ledger Hash Chain**

```
python -c "from stage_02_structured_outputs_tools import AuditLogger, SqliteLedger; logger = AuditLogger(SqliteLedger('data/finops_ledger.db')); print(logger.verify_integrity())"
```

## **Inspect Audit Trail via SQLite CLI**

l  
sqlite3 data/finop