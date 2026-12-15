# Financial Operations Agentic AI (`finops-agentic-ai-2027`)

An end-to-end 6-stage engineering architecture for autonomous fund reconciliation, cash shortfall resolution, and regulatory control verification. Designed around a daily institutional operations workflow—ingesting morning clearing and settlement feeds (`MT541`, `FEE_FEED`, `MT940`, CSV/PDF) and resolving cash and position breaks before market cut-off—the system pairs deterministic software controls with bounded AI reasoning.

---

## 6-Stage Progression

| Stage | Focus | Core Deliverables & Controls |
| :---- | :---- | :---- |
| **Stage 1** *(Completed)* | **LLMs, Tokens & Financial Determinism** | Shared resilient Gemini client, zero-shot trade/fee extraction, temperature & zero-drift checks, `429`/`503` retry backoff, local vs. cloud benchmarks |
| **Stage 2** *(Next)* | **Deterministic Tools & Schemas** | Pydantic v2 validation & normalization, `decimal.Decimal` arithmetic, SQLite ledger, SHA-256 audit log |
| **Stage 3** | **Bounded Investigations** | Step-bounded investigation loops and Model Context Protocol (MCP) read-only database/file queries |
| **Stage 4** | **Compliance Engine** | Hybrid RAG (vector \+ BM25 \+ reranking) over investment mandates with exact clause citations |
| **Stage 5** | **Multi-Agent Governance** | Dual-control / multi-role workflow separation with Human-in-the-Loop (HITL) approval gates |
| **Stage 6** | **Audited Settlement** | Guardrailed API, prompt-injection defenses, tracing & regression evals, and live operational UI |

---

## Current Baseline (Stage 1\)

* **Cloud Engine:** `gemini-3.5-flash-lite` (`$0.30` input / `$2.50` output per 1M tokens) configured via `GEMINI_API_KEY` and `GEMINI_MODEL`, powered by `shared/gemini_client.py` (`RatePacer`, error classification, and exponential retry backoff).  
* **Local Models (via Ollama):** `llama3.2:1b` as the lightweight default for constrained memory (8 GB RAM) and fast local checks, with `llama3.2:3b` available as an optional higher-reasoning local alternative. Always set `OLLAMA_KEEP_ALIVE=0` so weights unload immediately after inference.  
* **Benchmarks & Drift:** Verified across `T = 0.0, 0.3, 0.7` and 10-run zero-drift checks on `MT541` and `FEE_FEED` fixtures (`100.0%` exact match on `gemini-3.5-flash-lite`, `50.0%` on `llama3.2:3b`, and `0.0%` on `llama3.2:1b`), backed by 41 passing offline unit tests.

---

## Repository Layout

Current shared utilities, Stage 1 modules, fixtures, and documentation are in place; `stage_02_` through `stage_06_` show the planned full architecture from `docs/S00_6_Stage_Master_Plan.md`:

```
finops-agentic-ai-2027/
├── .gitignore
├── README.md
├── requirements.txt
├── shared/                              # [Implemented] Shared transport & resilience utilities
│   ├── __init__.py
│   ├── gemini_client.py
│   └── tests/
│       └── test_gemini_client.py
├── data/                                # [Implemented / Expanding] Synthetic fixtures & mandates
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
│   └── S01_LLMs_and_Tokens.md
├── stage_01_llms_and_tokens/            # [Implemented] Stage 1 baseline
│   ├── __init__.py
│   ├── token_counter.py
│   ├── fee_parser_zero_shot.py
│   ├── temperature_benchmarks.py
│   ├── benchmark_models.py
│   ├── results/
│   └── tests/
│       └── test_stage_01.py
├── stage_02_structured_outputs_tools/   # [Planned - Next]
│   ├── __init__.py
│   ├── schemas.py
│   ├── decimal_calculator.py
│   ├── sqlite_ledger.py
│   ├── audit_logger.py
│   └── tests/
│       └── test_stage_02.py
├── stage_03_investigating_breaks_mcp/   # [Planned]
│   ├── __init__.py
│   ├── mcp_server.py
│   ├── bounded_loop_agent.py
│   ├── tool_registry.py
│   └── tests/
│       └── test_stage_03.py
├── stage_04_agentic_rag_compliance/     # [Planned]
│   ├── __init__.py
│   ├── hybrid_retriever.py
│   ├── mandate_chunker.py
│   ├── rule_evaluator.py
│   └── tests/
│       └── test_stage_04.py
├── stage_05_multi_agent_desk_a2a/       # [Planned]
│   ├── __init__.py
│   ├── investigator_agent.py
│   ├── approver_agent.py
│   ├── state_graph.py
│   ├── human_review_queue.py
│   └── tests/
│       └── test_stage_05.py
└── stage_06_evals_guardrails_api/       # [Planned]
    ├── __init__.py
    ├── eval_harness.py
    ├── injection_guardrails.py
    ├── api_server.py
    ├── app.py
    └── tests/
        └── test_stage_06.py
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