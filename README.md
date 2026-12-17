# Financial Operations Agentic AI (`finops-agentic-ai-2027`)

An end-to-end 6-stage engineering architecture for autonomous fund reconciliation, cash shortfall resolution, and regulatory control verification. Designed around a daily institutional operations workflow—ingesting morning clearing and settlement feeds (`MT541`, `FEE_FEED`, `MT940`, CSV/PDF) and resolving cash and position breaks before market cut-off—the system pairs deterministic software controls with bounded AI reasoning.

---

## 6-Stage Progression

| Stage | Focus | Core Deliverables & Controls |
| :---- | :---- | :---- |
| **Stage 1** *(Completed)* | **LLMs, Tokens & Financial Determinism** | Shared resilient Gemini client, zero-shot trade/fee extraction, temperature & zero-drift checks, `429`/`503` retry backoff, local vs. cloud benchmarks |
| **Stage 2***(Completed)* | **Deterministic Tools & Schemas** | Pydantic v2 validation & normalization, `decimal.Decimal` arithmetic, append-only SQLite ledger (`data/finops_ledger.db`), SHA-256 hash-chained audit log, and self-contained unit tests |
| **Stage 3***(Next)* | **Bounded Investigations** | Step-bounded investigation loops and Model Context Protocol (MCP) read-only database/file queries |
| **Stage 4** | **Compliance Engine** | Hybrid RAG (vector \+ BM25 \+ reranking) over investment mandates with exact clause citations |
| **Stage 5** | **Multi-Agent Governance** | Dual-control / multi-role workflow separation with Human-in-the-Loop (HITL) approval gates |
| **Stage 6** | **Audited Settlement** | Guardrailed API, prompt-injection defenses, tracing & regression evals, and live operational UI |

---

## Current Baseline (Stage 1\)

* **Cloud Engine:** `gemini-3.5-flash-lite` (`$0.30` input / `$2.50` output per 1M tokens) configured via `GEMINI_API_KEY` and `GEMINI_MODEL`, powered by `shared/gemini_client.py` (`RatePacer`, error classification, and exponential retry backoff).  
* **Local Models (via Ollama):** `llama3.2:1b` as the lightweight default for constrained memory (8 GB RAM) and fast local checks, with `llama3.2:3b` available as an optional higher-reasoning local alternative. Always set `OLLAMA_KEEP_ALIVE=0` so weights unload immediately after inference.  
* **Benchmarks & Drift:** Verified across `T = 0.0, 0.3, 0.7` and 10-run zero-drift checks on `MT541` and `FEE_FEED` fixtures (`100.0%` exact match on `gemini-3.5-flash-lite`, `50.0%` on `llama3.2:3b`, and `0.0%` on `llama3.2:1b`), backed by 41 passing offline unit tests.

## Current Baseline (Stage 2\)

* **Persistence Strategy:**`SqliteLedger` defaults to `:memory:` for fast, isolated unit tests; `data/finops_ledger.db` (excluded via `.gitignore`) serves as the shared on-disk truth-layer for manual runs and Stage 3 investigations.  
* **Validation & Math:**`TradeRecord` and `LlmTelemetry` Pydantic v2 schemas enforce strict typing (rejecting float inputs) and exact `decimal.Decimal` settlement, FX conversion, and bps delta arithmetic.  
* **Auditability:** SHA-256 hash-chaining and SQLite `BEFORE UPDATE` / `BEFORE DELETE` triggers enforce an immutable, append-only `audit_ledger`.  
* **Verification:** Consolidated, self-contained `test_stage_02.py` suite passes in pytest; live disk check against `data/finops_ledger.db` verified `CHK-0530-01` logging, `CHK-BAD-01` float rejection, hash-chain integrity, and append-only trigger enforcement.

---

## Repository Layout

Current shared utilities, Stage 1 modules, fixtures, and documentation are in place; `stage_02_` through `stage_06_` show the planned full architecture from `docs/S00_6_Stage_Master_Plan.md`:

```
finops-agentic-ai-2027/
├── .env                                 # Local environment variables (gitignored)
├── .gitignore
├── README.md
├── requirements.txt
├── .vscode/
│   └── settings.json
├── config/
│   └── model_routing.yaml
├── data/                                # [Implemented] Fixtures, mandates, seeding script & local ledger
│   ├── finops_ledger.db                 # Persistent SQLite ledger (gitignored)
│   ├── init_ledger.py
│   ├── synthetic_trades.py
│   ├── raw_custodian_feeds/
│   └── sample_mandates/
├── docs/
│   ├── S00_6_Stage_Master_Plan.md
│   ├── S00_Setup_and_Configuration_Guide.md
│   ├── S01_LLMs_and_Tokens.md
│   └── S02_Structured_Outputs_and_Tools.md
├── shared/                              # [Implemented] Shared LLM client, routing & resilience utilities
│   ├── __init__.py
│   ├── gemini_client.py
│   ├── llm_client.py
│   ├── routing.py
│   └── tests/
│       ├── test_gemini_client.py
│       ├── test_llm_client.py
│       └── test_routing.py
├── stage_01_llms_and_tokens/            # [Implemented] Stage 1 baseline
│   ├── __init__.py
│   ├── benchmark_models.py
│   ├── fee_parser_zero_shot.py
│   ├── temperature_benchmarks.py
│   ├── token_counter.py
│   ├── results/                         # benchmark JSON runs (gitignored)
│   └── tests/
│       └── test_stage_01.py
├── stage_02_structured_outputs_tools/   # [Implemented] Stage 2 deterministic tools & audit ledger
│   ├── __init__.py
│   ├── audit_logger.py
│   ├── decimal_calculator.py
│   ├── schemas.py
│   ├── sqlite_ledger.py
│   └── tests/
│       └── test_stage_02.py
├── stage_03_investigating_breaks_mcp/   # [Empty / Next]
├── stage_04_agentic_rag_compliance/     # [Empty / Planned]
├── stage_05_multi_agent_desk_a2a/       # [Empty / Planned]
└── stage_06_evals_guardrails_api/       # [Empty / Planned]
```

---

## Quick Start

1. **Create and activate a virtual environment (PowerShell):**

```
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install google-genai pytest
```

2. **Set environment variables:**

```
$env:OLLAMA_KEEP_ALIVE = "0"
$env:GEMINI_API_KEY = "YOUR_REAL_GEMINI_API_KEY"
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
```

3. **Run offline shared & Stage 1 tests (41 tests):**

```
python -m pytest shared/tests/test_gemini_client.py stage_01_llms_and_tokens/tests/test_stage_01.py -v
```

4. **Run the Stage 1 benchmark:**

```
python -m stage_01_llms_and_tokens.benchmark_models --providers ollama gemini --ollama-model llama3.2:1b --gemini-model gemini-3.5-flash-lite --drift-runs 10
```

---

## Documentation

* [`docs/S00_6_Stage_Master_Plan.md`](http://docs/S00_6_Stage_Master_Plan.md) — Full 6-stage architecture, operational crisis narrative, and capability gates.  
* [`docs/S00_Setup_and_Configuration_Guide.md`](http://docs/S00_Setup_and_Configuration_Guide.md) — Environment setup, PowerShell verification, troubleshooting, and workflow guide.  
* [`docs/S01_LLMs_and_Tokens.md`](http://docs/S01_LLMs_and_Tokens.md) — Stage 1 empirical benchmark report, failure analysis, and Stage 2 handoff.  
* [`docs/S02_Structured_Outputs_and_Tools.md`](http://docs/S02_Structured_Outputs_and_Tools.md) — Stage 2 deterministic schemas, SQLite ledger implementation, SHA-256 audit log, and Stage 3 handoff.