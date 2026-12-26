# Financial Operations Agentic AI (`finops-agentic-ai-2027`)

A six-stage engineering portfolio exploring how deterministic financial controls and bounded AI reasoning can support institutional fund reconciliation, cash-shortfall investigation, and regulatory control verification.

The project is built around a synthetic morning-operations scenario: investigate a **$4.2 million cash deficit** and **15,000 unaccounted equity shares**, using settlement and position data alongside an auditable ledger. The design separates deterministic financial calculations and controls from the reasoning layer.

> **Project status:** Stages 1 and 2 are completed. Stage 3 has an implemented deterministic investigation harness and read-only, MCP-style tool layer. Stages 4–6 are planned. The current Stage 3 implementation is not yet a live LLM-driven ReAct agent or a demonstrated MCP protocol server.

## Six-stage progression

| Stage | Focus | Core deliverables and controls | Status |
| :--- | :--- | :--- | :--- |
| **1** | **LLMs, Tokens & Financial Determinism** | Resilient Gemini client, zero-shot trade/fee extraction, temperature and repeatability checks, retry/backoff, local-vs-cloud benchmarks | Completed |
| **2** | **Structured Outputs & Deterministic Tools** | Pydantic v2 validation, strict financial typing, `Decimal` arithmetic, SQLite ledger, SHA-256 hash-chained audit log | Completed |
| **3** | **Investigating Breaks with MCP-style Tools** | Read-only SQLite query interface, typed tool registry, bounded investigation loop, evidence-linked cash/quantity findings, audit-chain verification, intake idempotency | Implemented prototype |
| **4** | **Agentic RAG Compliance** | Hybrid retrieval (vector + BM25 + reranking) over investment mandates, with exact clause citations | Planned |
| **5** | **Multi-Agent Desk / A2A** | Multi-role workflow separation, dual-control and human-in-the-loop approval gates | Planned |
| **6** | **Evals, Guardrails & API** | Guardrailed API, prompt-injection defenses, tracing, regression evaluations and operational interface | Planned |

## Stage 1 — LLMs, tokens and financial determinism

Stage 1 compares local and cloud models on a small set of synthetic financial fixtures.

- **Cloud engine:** Gemini, configured through `GEMINI_API_KEY` and `GEMINI_MODEL`, using the shared client in `shared/gemini_client.py`.
- **Local models:** Ollama models including `llama3.2:1b` and `llama3.2:3b`.
- **Resilience:** error classification, rate-limit handling, pacing and exponential retry backoff.
- **Evaluation:** extraction exact-match checks, latency and token/cost measurements, temperature comparisons and repeated-run drift checks.

The recorded benchmark results were 100% exact match for Gemini, 50% for `llama3.2:3b`, and 0% for `llama3.2:1b` on the tested fixtures. These are results for the small fixture set, not a general measure of model accuracy. The zero-drift check likewise applies only to the tested fixture and repeated runs.

## Stage 2 — Structured outputs and deterministic tools

Stage 2 establishes the deterministic financial and audit foundation used by later stages.

- **Validation:** Pydantic v2 schemas enforce strict input contracts, reject unexpected fields and prevent float inputs from silently entering exact financial calculations.
- **Financial arithmetic:** `decimal.Decimal` is used for settlement, FX and basis-point calculations, with explicit rounding rules.
- **Persistence:** SQLite stores the ledger and audit events. The on-disk database `data/finops_ledger.db` is local and gitignored; tests can use isolated in-memory or temporary databases.
- **Auditability:** audit entries are SHA-256 hash-chained. SQLite triggers block ordinary updates and deletions, while the hash chain makes tampering detectable. This is tamper-evident rather than tamper-proof against a privileged actor who can alter the database file and its schema.
- **Reconciliation:** settlement amounts are retained and compared with independently computed expected amounts; variances and reconciliation statuses are recorded.

The Stage 2 test suite previously reported **51 passing tests** in the user's local environment. Re-run the suite against the current checkout to verify the present state.

## Stage 3 — Bounded investigation of reconciliation breaks

Stage 3 applies a bounded investigation workflow to a synthetic morning-break scenario.

### Scenario

The seeded fixture represents:

- **Cash:** expected USD 4,200,000.00; observed USD 0.00; variance USD -4,200,000.00.
- **Equity quantity:** expected 15,000 shares; observed 0; variance -15,000 shares.

These are synthetic fixture values, not live market or custodian data.

### Implemented components

- **Read-only ledger interface (`mcp_server.py`):** predefined database operations, read-only SQLite connections, query-only mode and SQL authorizer controls. The interface exposes narrow operations rather than arbitrary SQL execution.
- **Typed tool registry (`tool_registry.py`):** Pydantic-validated arguments, a fixed allow-list of tools, structured error responses, per-tool timeouts and tool-call result caching.
- **Bounded investigation loop (`bounded_loop_agent.py`):** a configurable step limit, wall-clock deadline, planner timeout and repeated-tool-call guard.
- **Evidence validation:** cash and quantity findings are checked against the corresponding position evidence and their reported variances.
- **Audit verification:** SHA-256 chain verification checks the genesis link and entry hashes, and reports whether verification covered the full ledger or only a limited prefix.
- **Intake idempotency:** business-message arrivals are tracked separately from tool-call caching, with controlled retry handling for exceptional outcomes.

### Current limitations

- The default planner is deterministic. The loop is structured to support a future LLM planner, but live LLM-driven ReAct behaviour has not yet been demonstrated.
- The read-only interface is MCP-style in its tool separation and contracts; a live MCP protocol server/client integration has not yet been demonstrated.
- Python thread timeouts return control to the caller but cannot forcibly stop a task that is already running. The current implementation documents this limitation; a process boundary or enforceable client/network timeout is preferable for untrusted or live LLM calls.
- Findings are evidence-checked against the synthetic position rows. The scenario does not, by itself, prove the operational root cause of the cash and share breaks.

### Stage 3 verification

The previously supplied local run reported **37 passed in 0.32s** on Windows, Python 3.13.17 and pytest 9.2.0. The consolidated Stage 3 test file has since been updated to retain the earlier integration tests alongside the newer validation regressions; rerun it before treating that result as the current combined-suite result.

```powershell
python -m pytest stage_03_investigating_breaks_mcp/tests/test_stage_03.py -v
```

## Quick start

### 1. Create a virtual environment (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 2. Configure environment variables

```powershell
$env:OLLAMA_KEEP_ALIVE = "0"
$env:GEMINI_API_KEY = "YOUR_GEMINI_API_KEY"
$env:GEMINI_MODEL = "YOUR_CONFIGURED_GEMINI_MODEL"
```

A Gemini API key is required for cloud inference and related benchmark runs. Offline tests should use the project's test configuration and mocks where provided.

### 3. Run the test suites

```powershell
python -m pytest shared/tests stage_01_llms_and_tokens/tests stage_02_structured_outputs_tools/tests stage_03_investigating_breaks_mcp/tests -v
```

### 4. Run the Stage 1 benchmark

```powershell
python -m stage_01_llms_and_tokens.benchmark_models --providers ollama gemini --ollama-model llama3.2:1b --gemini-model "$env:GEMINI_MODEL" --drift-runs 10
```

## Documentation

- [Six-Stage Master Plan](docs/S00_6_Stage_Master_Plan.md)
- [Setup and Configuration Guide](docs/S00_Setup_and_Configuration_Guide.md)
- [Stage 1 — LLMs and Tokens](docs/S01_LLMs_and_Tokens.md)
- [Stage 2 — Structured Outputs and Tools](docs/S02_Structured_Outputs_and_Tools.md)
- [Stage 3 — Bounded Investigations and MCP](docs/S03_Bounded_Investigations_and_MCP.md)
