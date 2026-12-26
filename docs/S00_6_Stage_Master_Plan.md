# Financial Operations Agentic AI Master Plan

An End-to-End Engineering Architecture for Autonomous Fund Reconciliation, Cash Shortfall Resolution, and Regulatory Control Verification

# 1\. Executive Overview & The Operational Crisis Arc

## 1.1 The Operational Setting: 05:30 AM Liquidity Crisis

Every trading day begins in institutional asset management under rigid, non-negotiable time horizons. At 05:30 AM, an institutional hedge fund's automated ingest jobs fetch end-of-day balances and raw clearing reports from primary prime brokers and custodian banks. The fund holds positions across multiple asset classes: global equities, corporate debt, sovereign bonds, and foreign exchange derivatives.

By 06:15 AM, the operations desk discovers two severe operational breaks across portfolio records:

- An unaccounted cash deficit of \$4,200,000 across settlement accounts.
- A position break consisting of 15,000 unaccounted shares of a high-volatility semiconductor corporate equity across prime clearing feeds.

If these discrepancies remain unresolved by 08:30 AM, the portfolio cannot generate an authoritative Net Asset Value (NAV). The trading desk cannot open new positions, collateral calls from counterparty clearinghouses cannot be validated, and the fund faces intraday penalty rates alongside mandatory disclosure requirements under SEC, FINRA, and MiFID II operational risk mandates.

## 1.2 The Systemic Narrative: From Raw Input to Governed Autonomous Resolution

The 6-stage engineering plan translates this acute operational failure into an end-to-end, multi-agent automated pipeline. Rather than treating artificial intelligence as a speculative advisory chat interface, this architecture positions agentic systems as deterministic, auditable software engines embedded inside production financial infrastructure.

```
[Raw Ingestion (05:30 AM)]
  Unstructured PDFs, SWIFT MT940, Messy CSV Feeds
         │
         ▼
[Stage 1: LLMs & Token Economics] ──> Exact Numerical Ingestion & Token-Level Determinism
         │
         ▼
[Stage 2: Deterministic Tools]    ──> Pydantic Schemas, Decimal Arithmetic & Immutable Hash Logs
         │
         ▼
[Stage 3: Bounded Investigations]  ──> Read-Only MCP-Style Tools & Evidence Validation
         │
         ▼
[Stage 4: Live Agent & Compliance] ──> LLM ReAct, MCP Protocol & Hybrid RAG
         │
         ▼
[Stage 5: Multi-Agent Governance]  ──> Dual-Control Separation (Investigator vs Approver Agent)
         │
         ▼
[Stage 6: Audited Settlement]     ──> Guardrailed API, CI/CD Evals & Real-Time Operational UI
```

The system ingests raw custodian feeds, validates structures via strict mathematical schemas, executes bounded investigation routines through read-only tools, aligns remediation actions against legal fund investment mandates, enforces multi-agent separation of powers, and delivers auditability under operational guardrails.

# 2\. Core Architectural & Engineering Principles

## 2.1 Working Systems Over Certificates

Institutional financial systems require verifiable functionality over theoretical credentials. Every concept must be demonstrated via runnable, version-controlled code, explicit automated tests, deterministic type schemas, and mathematically sound data operations. If a script cannot reliably parse an edge-case transaction or safely reject an unauthorized wire instruction, it does not belong in production.

## 2.2 Rigorous Evals and Quantitative Proof

LLMs introduce non-deterministic operational risks into workflows that require absolute precision. To mitigate this:

- No prompt, agentic loop, or tool architecture is promoted without baseline evaluation datasets.
- Systems are measured across parsing accuracy (exact token match and schema alignment), latency, token utilization cost, and tool invocation efficiency.
- Benchmark regressions are treated as code defects. Every stage maintains automated evaluation harnesses measuring performance before and after architectural changes.

## 2.3 Deep Financial Domain Expertise Synthesized with Agent Design

Generic agent design patterns frequently fail when exposed to financial realities. Agentic models cannot perform floating-point mathematical calculations inside their context windows without drift. Large context windows cannot replace authoritative double-entry accounting records.

This architecture combines standard transaction lifecycle mechanics—including SWIFT message standards, trade settlement lifecycles (T+1), custody reconciliations, ISDA collateral rules, and regulatory controls—with modern software primitives: tool invocation, constrained context engineering, Model Context Protocol integration, and multi-agent consensus protocols.

## 2.4 Building in Public & Enterprise Documentation

All components are engineered to institutional engineering standards. Source code lives in a clean, reproducible repository, accompanied by technical documentation, configuration schemas, evaluation results, and architectural decision records.

# 3\. Production Repository Architecture

The codebase is organized as a modular, single-repository system (`finops-agentic-ai-2027/`), structured by operational stage, with shared transport/resilience utilities in `shared/` and pytest `rootdir` configured to `.`:

```
finops-agentic-ai-2027/
├── .gitignore
├── README.md
├── requirements.txt
├── config/
│   └── model_routing.yaml
├── data/                                # [Implemented / Expanding] Fixtures, mandates & local ledger
│   ├── finops_ledger.db                 # Persistent SQLite ledger (gitignored)
│   ├── init_ledger.py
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
│   ├── S02_Structured_Outputs_and_Tools.md
│   └── S03_Bounded_Investigations_and_MCP.md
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
├── stage_03_investigating_breaks_mcp/   # [Implemented] Deterministic bounded investigation prototype
│   ├── __init__.py
│   ├── schemas.py
│   ├── mcp_server.py
│   ├── tool_registry.py
│   ├── bounded_loop_agent.py
│   └── tests/
│       └── test_stage_03.py
├── stage_04_live_agent_compliance/       # [Planned]
│   ├── __init__.py
│   ├── react_agent.py
│   ├── mcp_client.py
│   ├── mcp_server.py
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

# 4\. Stage-by-Stage Engineering Progression

## 4.1 Stage 1: Reading the Mess — LLMs, Tokens & Determinism

- Estimated Effort: 2.5–3 Days (20–24 Engineering Hours)
- Core Financial Problem: Prime broker reconciliations, custodial SWIFT statements, and counterparty trade confirmations arrive in inconsistent, semi-structured formats (raw TXT, misaligned CSV, semi-structured PDF text). Human operators spend hundreds of hours manually keying figures into internal accounting software, leading to transcription errors and operational fatigue.
- Architectural Solution: Systematic exploration of foundational LLM parameters. Analyze tokenization edge cases where floating-point amounts and settlement dates are corrupted by token boundaries. Enforce temperature-zero determinism, optimize context window allocation, and contrast local constrained inference (`llama3.2:1b`) against cloud LLMs (`gemini-3.5-flash-lite`, with `gemini-3.1-flash-lite` referenced in earlier benchmark runs).
- Operational Narrative Link: The 05:30 AM data ingestion batch arrives containing an ill-formatted, unparsed custodian transaction log detailing multi-million dollar cash movements.
- Verification Gate:
  - A CLI-based ingestion test parsing synthetically corrupted custodian fee structures and SWIFT MT541 fixtures.
  - Zero-drift verification: Identical token outputs across 10 consecutive runs using `temperature=0.0`.
  - Quantitative token economics analysis comparing local inference against cloud API costs for 100,000 daily trade confirmations.

## 4.2 Stage 2: Connecting to Truth — Structured Outputs, Deterministic Tools & Audit Logs

- Estimated Effort: 4–5 Days (32–40 Engineering Hours)
- Core Financial Problem: LLMs cannot perform reliable arithmetic calculations natively. In financial systems, a single floating-point inaccuracy can produce reconciliation breaks that violate statutory capital rules. Unstructured text responses cannot be safely piped into core ledgers.
- Architectural Solution: Implementation of strict schema validation using Pydantic, JSON Schema constraints, and function calling. Complete elimination of LLM-native arithmetic: all calculations are routed via deterministic Python tools utilizing `decimal.Decimal` to avoid floating-point drift. All ledger updates are recorded to an append-only SQLite transactional database, linked by a SHA-256 cryptographic audit trail.
- Operational Narrative Link: The unparsed data is transformed into validated database rows. The system exposes the \$4,200,000 cash deficit, discovering that the break originates from an unrecorded settlement payout combined with anomalous prime broker borrowing fees.
- Verification Gate:
  - Strict schema parsing producing zero schema validation errors across 500 test trades.
  - Pure deterministic arithmetic: Complete isolation of LLM from calculations, verified by unit tests confirming accurate cent and basis-point precision.
  - Audit-log verification confirming that ledger writes are represented in the SHA-256 hash chain.

## 4.3 Stage 3: Investigating Breaks — Deterministic Bounded Investigation Prototype

- Estimated Effort: 4.5–5.5 Days (36–44 Engineering Hours)
- Core Financial Problem: Unconstrained autonomous agents can fall into infinite loops, execute destructive modifications on core banking databases, or trigger excessive API consumption costs when encountering ambiguous data.
- Architectural Solution: Implementation of a deterministic bounded investigation harness with MCP-style Python tools. The current prototype enforces read-only SQLite access, allow-listed typed tool calls, bounded execution, intake deduplication and retry limits, audit-chain verification, and evidence validation for separate cash and quantity findings. It is not yet an LLM-driven ReAct planner and does not demonstrate a live MCP protocol transport server; those remain future integration work.
- Operational Narrative Link: The prototype investigates the synthetic $4,200,000 cash deficit and 15,000-share position break using the Stage 2 SQLite truth layer. It produces separate evidence-grounded findings. The fixture values do not establish a real-world root cause.
- Verification Gate:
  - Read-only enforcement blocks writes, DDL, and database attachment.
  - Bounded tool/planner execution returns structured failure outcomes for errors and timeouts.
  - Findings cite appropriate position evidence and reconcile expected, actual, and variance values.
  - Audit-chain verification reports whether the full chain or only a limited prefix was checked.
  - Stage 3 test suite: **50 passed in 1.44s** (user-supplied local run; no GitHub Actions/CI result is asserted).

## 4.4 Stage 4: Live Agent Integration — ReAct, MCP & Compliance RAG

- Estimated Effort: 6–7.5 Days (48–60 Engineering Hours)
- Core Financial Problem: Stage 3 proves that investigation tools can be executed within deterministic limits, but it does not yet demonstrate an LLM choosing tools and adapting its investigation from returned evidence. An in-process MCP-style interface also does not prove interoperability through the Model Context Protocol. The agent must additionally ground its compliance assessment in the fund's investment mandates and restrictions.
- Architectural Solution: Build Stage 4 in two connected parts:
  - **Live agent and MCP foundation:** Replace or supplement the Stage 3 deterministic planner with an LLM-driven ReAct loop. The agent selects from explicitly exposed tools, inspects structured results, and decides whether another tool call is justified or whether it has sufficient evidence to stop. Expose investigation tools through a real MCP server and connect through an MCP client using the protocol, rather than direct in-process dispatch. Preserve Stage 3's step limits, deadlines, read-only controls, typed tool contracts, and evidence validation.
  - **Compliance RAG:** Add a hybrid retrieval pipeline combining sparse lexical search (BM25) for exact clauses and identifiers with dense semantic retrieval for conceptual policy matching. Rank and deduplicate mandate excerpts, then provide clause-level citations to ground the agent's compliance assessment.
- Operational Narrative Link: Before recommending a liquidity transfer to cover the $4,200,000 cash shortfall, the live agent uses MCP-connected investigation tools to examine available evidence, then retrieves the Global Macro Liquidity Mandate to assess counterparty exposure limits and cash concentration covenants. It must distinguish verified evidence from unresolved questions. Retrieval does not itself authorize a transfer.
- Verification Gate:
  - **ReAct behaviour:** Tests demonstrate that the LLM can select an appropriate tool, interpret its structured result, make a subsequent tool decision, and stop when evidence is sufficient or execution limits are reached.
  - **MCP interoperability:** An MCP client successfully discovers and invokes tools exposed by the MCP server through the actual protocol; tests cover invalid arguments, tool errors, and transport failure handling.
  - **Guardrail preservation:** Live agent calls remain subject to bounded steps, execution deadlines, read-only tool access, and evidence validation.
  - **Hybrid retrieval evaluation:** BM25 plus dense retrieval is evaluated against a labelled mandate-clause dataset, with a target of greater than 90% precision at retrieving relevant clauses.
  - **Negative covenant detection:** Retrieval and agent evaluation identify explicit compliance prohibitions and cite the supporting clause.
  - **Context footprint:** Agent prompt context remains strictly bounded under 4,000 tokens per evaluation query.
## 4.5 Stage 5: Dividing Authority — Multi-Agent Desk, A2A & Human-in-the-Loop

- Estimated Effort: 5–6 Days (40–48 Engineering Hours)
- Core Financial Problem: Regulatory frameworks (SOX Section 404, Basel Committee Operational Risk) prohibit unilateral authority over ledger adjustments. A single autonomous agent cannot be permitted to diagnose a break and simultaneously execute a multi-million-dollar cash transfer without independent verification and segregation of duties.
- Architectural Solution: Architecture of a multi-agent separation-of-powers desk using an explicit StateGraph orchestration framework.
- Agents:
  - **Investigator Agent:** Analyzes the discrepancies, retrieves supporting records, and formulates a remediation proposal.
  - **Approver Agent:** Operates under separate system instructions, independently evaluating the proposal against risk models and mandate limits.
  - **Human-in-the-Loop (HITL) Queue:** Any transaction exceeding predetermined financial thresholds (e.g., greater than \$1,000,000) or failing deterministic rule checks pauses the state graph, routing a structured payload to an operations manager for explicit cryptographic sign-off.
- Operational Narrative Link: The Investigator Agent proposes an intraday collateral sweep of \$4,200,000 from an auxiliary reserve account to cover the deficit. The Approver Agent validates that the auxiliary account holds sufficient unencumbered liquidity. Because the transfer exceeds the \$1,000,000 threshold, the state machine enters a pending state, generating a structured operational ticket for human approval at 07:15 AM.
- Verification Gate:
  - Dual-agent validation test: Systematic rejection of unauthorized remediation proposals lacking Approver Agent signature.
  - HITL suspension test: State graph transitions into a serialized pause state when monetary thresholds are exceeded, resuming only upon receiving valid authorization input.
  - A2A message serialization: Inter-agent state representations conform to typed Pydantic structures.

## 4.6 Stage 6: Surviving Audits & Attacks — Evals, Guardrails, Observability & Live Web App

- Estimated Effort: 4.5–5.5 Days (36–44 Engineering Hours)
- Core Financial Problem: Financial systems are subject to adversarial threats, prompt injection attacks, drift over time, and strict internal compliance audits. Systems operating without continuous telemetry, guardrails, and deterministic testing fail institutional deployment criteria.
- Architectural Solution: Production hardening of the reconciliation pipeline. Integration of input and output guardrails to detect adversarial prompt injections and prevent unauthorized disclosures. Comprehensive evaluation suites measuring precision, recall, and false-positive escalation rates. Packaging of the entire workflow into an authenticated REST API and an operational web dashboard displaying live agent traces, state machine graphs, break resolutions, and complete historical audit logs.
- Operational Narrative Link: At 07:45 AM, the operations desk reviews the live dashboard. The \$4,200,000 cash shortfall is resolved via the authorized sweep, the 15,000-share failed delivery is isolated with counterparty prime broker claims filed, and the complete audit trail is preserved for regulatory examination.
- Verification Gate:
  - Security guardrail challenge: Complete neutralization of 20 adversarial injection attacks attempting to alter wire destination accounts or bypass approvals.
  - Automated CI/CD regression suite: Evaluation harness executing end-to-end verification runs across historical reconciliation test sets with 100% data pass-through.
  - Real-time operational interface: Fully functional web application displaying active system status, multi-agent traces, and operational metrics.

# 5\. Timeline & Sustainable Daily Rhythm

## 5.1 Stage Effort Summary

| Stage Number & Focus Area | Target Days | Target Hours | Core Output |
| :---: | :---: | :---: | :---: |
| **Stage 1:** LLMs, Tokens & Determinism | 2.5–3.0 Days | 20–24 Hours | Zero-drift parsing CLI & token economics model |
| **Stage 2:** Structured Outputs, Tools & Audit Logs | 4.0–5.0 Days | 32–40 Hours | Pydantic validation layer & SHA-256 SQLite ledger |
| **Stage 3:** Bounded Investigations | 4.5–5.5 Days | 36–44 Hours | Deterministic bounded investigation prototype & read-only MCP-style tools |
| **Stage 4:** Live ReAct Agent, MCP & Compliance RAG | 6.0–7.5 Days | 48–60 Hours | LLM-driven agent, protocol-connected tools & cited mandate retrieval |
| **Stage 5:** Multi-Agent Desk & HITL Orchestration | 5.0–6.0 Days | 40–48 Hours | Dual-agent StateGraph with approval pause gates |
| **Stage 6:** Evals, Guardrails & Production API UI | 4.5–5.5 Days | 36–44 Hours | Hardened API, guardrails, CI/CD evals & dashboard |
| **Total Program Scope** | **26.5–33.0 Days** | **212–264 Hours** | **Production-Ready Autonomous FinOps Platform** |

## 5.2 Sustainable 8-Hour Daily Engineering Structure

```
[08:00 - 10:30] Block 1: Architecture & Failure Modes (2.5h)
      │
      ▼
[10:45 - 13:45] Block 2: Hands-On Build & Adversarial Testing (3.0h)
      │
      ▼
[14:45 - 16:15] Block 3: Verification & Benchmark Logging (1.5h)
      │
      ▼
[16:30 - 17:30] Block 4: Version Control & Portfolio Documentation (1.0h)
```

### Block 1: Architectural Mechanics & Failure Mode Framing (2.5 Hours)

Focus entirely on theoretical architecture, API specifications, and understanding failure conditions. Read relevant whitepapers, documentation, and source libraries. Analyze how financial processes break when exposed to software bugs, and draft interface schemas prior to implementation.

### Block 2: Hands-On Build & Adversarial Testing Lab (3.0 Hours)

Active software implementation. Write core functions, construct tools, build agents, and establish network pipelines. Implement edge cases and attempt to break the system: introduce missing payload fields, trigger infinite loops, inject bad prompts, and intentionally distort data formats.

### Block 3: Verification, Profiling & Benchmark Logging (1.5 Hours)

Systematically evaluate performance against Stage Verification Gates. Execute test suites, record token consumption, measure latency across models, profile local RAM utilization, and record benchmark outputs in tracking logs.

### Block 4: Git Commit, Code Cleanup & Portfolio Documentation (1.0 Hour)

Document engineering progress. Structure clean Git commits with descriptive messages, write unit tests for the day's components, update the repository README.md, and compile structured engineering notes for the final project archive.

# 6\. Technical Stack & Hardware Optimization

The system is configured to operate effectively on constrained developer hardware (Windows 11 with 8GB RAM) by splitting workloads between optimized local SLMs (Small Language Models) and high-throughput cloud APIs.

```
┌──────────────────────────────────────────────────────────┐
│                   Windows 11 (8GB RAM)                   │
│                                                          │
│  ┌─────────────────────────────┐  ┌───────────────────┐  │
│  │ Local SLM (Ollama)          │  │ Development Stack │  │
│  │ Model: llama3.2:1b          │  │ Python 3.11+      │  │
│  │ Memory: OLLAMA_KEEP_ALIVE=0 │  │ VS Code           │  │
│  │ Context: Strict 4k limit    │  │ SQLite / Pydantic │  │
│  └─────────────┬───────────────┘  └─────────┬─────────┘  │
│                │                            │            │
└────────────────┼────────────────────────────┼────────────┘
                 │                            │
                 │     Hybrid API Route       │
                 ▼                            ▼
┌──────────────────────────────────────────────────────────┐
│ Google Gemini API (gemini-3.5-flash-lite)                │
│ Heavy synthesis, multi-turn reasoning, multi-agent desk  │
└──────────────────────────────────────────────────────────┘
```

## 6.1 Local SLM Runtime: Ollama with Llama-3.2-1B

- Model: `llama3.2:1b` (1.2 billion parameters, 4-bit quantization).
- Local Resource Footprint: Requires \~1.3GB to 1.8GB VRAM/RAM during inference, leaving \~6GB of system memory available for the OS, Python runtimes, and local developer tooling.
- Memory Management Directive: Set Windows environment variable `OLLAMA_KEEP_ALIVE=0`. This forces Ollama to unload model weights from memory immediately following inference, preventing background resource exhaustion on 8GB host systems.
- Operational Scope: Parsing structured transaction strings, extracting isolated fields, running deterministic validation routines, and executing unit-level agent tasks.

## 6.2 Cloud High-Throughput Engine: Google Gemini 3.5 Flash-Lite

- Model: `gemini-3.5-flash-lite` (default cloud model; \$0.30 input / \$2.50 output per 1M tokens; `gemini-3.1-flash-lite` used in earlier Stage 1 benchmark runs).
- Operational Scope: Structured financial message parsing (MT541, FEE_FEED), long-document mandate RAG analysis, multi-agent debate and approval governance, synthetic dataset generation, and final compliance synthesis.
- Cost & Latency Strategy: Provides fast execution speeds, retry resilience for transient 429/503 responses, and low cost per 1M tokens, maintaining operational sustainability.

## 6.3 Local Development Environment & Tooling

- Operating System: Windows 11 Home/Pro (Optimization: Disable non-essential background startup processes to preserve baseline RAM).
- Runtime: Python 3.11+ (CPython) managed via venv virtual environments (tested with Python 3.13.x on Windows).
- Primary Libraries:
  - `pydantic` (v2.x): High-speed data parsing and strict type-validation schemas.
  - `sqlite3`: Native relational database engine requiring minimal system overhead.
  - `mcp`: Standard implementation libraries for the Model Context Protocol.
  - `rank_bm25` & `chromadb`: In-memory and disk-persisted sparse/dense retrieval indices.
  - `fastapi` & `uvicorn`: Asynchronous web API server for audit telemetry.
  - `streamlit`: Lightweight user interface dashboard for real-time portfolio monitoring.
- Editor: Visual Studio Code configured with the Python and Pylance extensions, configured with memory optimization flags for low-RAM Windows environments.
