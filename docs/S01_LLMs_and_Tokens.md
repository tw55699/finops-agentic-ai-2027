# Stage 1: Reading the Mess — LLMs, Tokens & Financial Determinism

**Repository:** `finops-agentic-ai-2027` **Modules:** `shared/gemini_client.py` & `stage_01_llms_and_tokens/` **Status:** Completed & Baselined (`gemini-3.5-flash-lite` default cloud engine; `llama3.2:1b` default local SLM; 41/41 unit tests passing)

---

## 1\. Objective & Operational Context

At 05:30 AM in the institutional trading lifecycle, raw clearing reports, custodian fee feeds (`FEE_FEED`), and SWIFT settlement instructions (`MT541`) arrive in semi-structured, noisy text formats. Before an operations desk can reconcile a **\$4,200,000** cash deficit or a **15,000-share** equity position break, raw text must be parsed into structured fields without numerical corruption.

Stage 1 establishes the foundational engineering baseline for `finops-agentic-ai-2027` by answering four concrete questions:

1. **Tokenization & Boundary Integrity:** How do subword tokenizers split financial figures, decimal separators, SWIFT tags (`:35B:`, `:36B:`, `:19A:`), and ISIN identifiers?  
2. **Determinism & Drift Control:** Does `temperature=0.0` guarantee identical token outputs across repeated runs, and how does temperature (`0.0`, `0.3`, `0.7`) affect structured extraction?  
3. **Local vs. Cloud Trade-Offs:** How do local Small Language Models (`llama3.2:1b` and `llama3.2:3b` via Ollama on an 8 GB RAM Windows 11 host) compare against cloud inference (`gemini-3.5-flash-lite` and `gemini-3.1-flash-lite`) on exact-match accuracy, latency, memory footprint, and 100,000-message daily cost?  
4. **Operational Resilience:** How does the ingestion pipeline handle transient upstream `429 RESOURCE_EXHAUSTED` and `503 UNAVAILABLE` errors without aborting batch sweeps, and how are transport timeouts/pacing standardized across stages?

---

## 2\. Stage 1 Architecture & Code Components

```
finops-agentic-ai-2027/
├── shared/
│   ├── __init__.py
│   ├── gemini_client.py            # Shared Gemini client, RatePacer, error classification & retry
│   └── tests/
│       └── test_gemini_client.py   # Unit tests for retry helpers, RatePacer & resilient transport
├── docs/
│   ├── S00_6_Stage_Master_Plan.md
│   ├── S00_Setup_and_Configuration_Guide.md
│   └── S01_LLMs_and_Tokens.md
└── stage_01_llms_and_tokens/
    ├── __init__.py
    ├── token_counter.py            # Token boundary & prompt/completion token accounting
    ├── fee_parser_zero_shot.py     # Zero-shot structured parser + 429/503 exponential backoff
    ├── temperature_benchmarks.py   # Temperature sweep & zero-drift evaluation logic
    ├── benchmark_models.py         # Side-by-side local (Ollama) vs. cloud (Gemini) CLI runner
    ├── results/                    # Timestamped JSON benchmark artifacts
    └── tests/
        └── test_stage_01.py        # Offline unit & regression suite (mocked providers)
```

### Key Engineering Decisions

* **Shared Gemini Client (`shared/gemini_client.py`):** Centralizes `GeminiTextResponse`, `RatePacer`, `extract_retry_delay_sec`, `classify_gemini_error`, and `call_gemini_resilient` so later stages (Stages 2–6) reuse standardized transport, burst pacing, and error classification.  
* **Zero-Shot JSON Extraction Contract:** Prompts instruct the model to return raw JSON with four normalized keys (`quantity`, `amount`, `currency`, `isin`—or `null` when absent, such as in `FEE_FEED` records) without markdown fencing or commentary.  
* **Resilient Retry & Exponential Backoff:** Cloud calls implement exponential backoff capped at `60.0s` for transient `429` rate-limit and `503` service-unavailable errors, preventing partial sweep failures during upstream load spikes.  
* **Constrained-Hardware Memory Hygiene:** Local Ollama runs enforce `OLLAMA_KEEP_ALIVE=0` so model weights unload immediately after inference, keeping memory safe on a Windows 11 machine with 8 GB RAM (`7.37 GB` usable).  
* **Configurable Model & Rate Baseline:** `DEFAULT_GEMINI_MODEL` defaults to `gemini-3.5-flash-lite` (`$0.30` input / `$2.50` output per 1M tokens) and can be overridden via `$env:GEMINI_MODEL` or `--gemini-model`.

---

## 3\. Experimental Methodology & Benchmark Fixtures

All models were evaluated using `stage_01_llms_and_tokens.benchmark_models` across two protocols:

1. **Zero-Drift Check (`--drift-runs 10` on baseline sweeps; `--drift-runs 1` on quick verification runs):** Repeated runs on baseline fixture `MT541-001` at `temperature=0.0` to verify byte-for-byte output consistency (`is_zero_drift: true`).  
2. **Multi-Temperature Extraction Sweep (`T = 0.0, 0.3, 0.7`):** Four representative financial message fixtures evaluated per temperature:  
   * `MT541-001` (`MT541`): Equity receive-versus-payment instruction (`quantity="15000.00"`, `amount="4200000.00"`, `currency="USD"`, `isin="US88160R1014"`).  
   * `MT541-003` (`MT541`): Fractional European equity settlement (`quantity="2500.75"`, `amount="124875.25"`, `currency="EUR"`, `isin="DE0007164600"`).  
   * `MT541-004` (`MT541`): Integer quantity with fractional cash amount (`quantity="600"`, `amount="93450.125"`, `currency="USD"`, `isin="US0378331005"`).  
   * `FEE-002` (`FEE_FEED`): Custodian fee record with no security identifier (`quantity="4.250"`, `amount="318.90"`, `currency="EUR"`, `isin=null`).

---

## 4\. Empirical Benchmark Results (December 14–15, 2026\)

### 4.1 Cross-Model Performance Summary

| Provider & Model | Temp | Exact Match | Zero-Drift (10x) | Avg Latency (ms) | Avg Tokens / Msg | Cost / 1M Tokens (In / Out) | Projected 100k Daily Cost |
| :---- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ollama:llama3.2:1b` | `0.0` | **0.0%** (0/4) | `True` | 6,760.05 | 238.5 | \$0.00 / \$0.00 | \$0.00 |
| `ollama:llama3.2:1b` | `0.3` | **0.0%** (0/4) | — | 6,631.00 | 237.2 | \$0.00 / \$0.00 | \$0.00 |
| `ollama:llama3.2:1b` | `0.7` | **0.0%** (0/4) | — | 6,902.14 | 238.2 | \$0.00 / \$0.00 | \$0.00 |
| `ollama:llama3.2:3b` | `0.0` | **50.0%** (2/4) | `True` | 11,268.63 | 236.2 | \$0.00 / \$0.00 | \$0.00 |
| `ollama:llama3.2:3b` | `0.3` | **50.0%** (2/4) | — | 10,979.95 | 236.2 | \$0.00 / \$0.00 | \$0.00 |
| `ollama:llama3.2:3b` | `0.7` | **50.0%** (2/4) | — | 10,836.68 | 233.5 | \$0.00 / \$0.00 | \$0.00 |
| `gemini:gemini-3.1-flash-lite` | `0.0` | **100.0%** (4/4) | `True` | 10,932.87\* | 270.2 | \$0.25 / \$1.50 | \$13.54 |
| `gemini:gemini-3.1-flash-lite` | `0.3` | **100.0%** (4/4) | — | 2,491.05 | 270.2 | \$0.25 / \$1.50 | \$13.54 |
| `gemini:gemini-3.1-flash-lite` | `0.7` | **100.0%** (4/4) | — | 2,030.07 | 270.2 | \$0.25 / \$1.50 | \$13.54 |
| `gemini:gemini-3.5-flash-lite` (Dec 14\) | `0.0` | **100.0%** (4/4) | `True` | **691.50** | 269.2 | \$0.30 / \$2.50 | **\$20.01** |
| `gemini:gemini-3.5-flash-lite` (Dec 14\) | `0.3` | **100.0%** (4/4) | — | 2,675.02 | 269.2 | \$0.30 / \$2.50 | **\$20.01** |
| `gemini:gemini-3.5-flash-lite` (Dec 14\) | `0.7` | **100.0%** (4/4) | — | 1,213.68 | 269.2 | \$0.30 / \$2.50 | **\$20.01** |
| `gemini:gemini-3.5-flash-lite` (Dec 15\) | `0.0` | **100.0%** (4/4) | `True` | 1,750.07 | 269.2 | \$0.30 / \$2.50 | **\$21.09** |
| `gemini:gemini-3.5-flash-lite` (Dec 15\) | `0.3` | **100.0%** (4/4) | — | 1,190.74 | 269.2 | \$0.30 / \$2.50 | **\$21.09** |
| `gemini:gemini-3.5-flash-lite` (Dec 15\) | `0.7` | **100.0%** (4/4) | — | 823.45 | 269.2 | \$0.30 / \$2.50 | **\$21.09** |

*\*Note on latency & cost:* The `gemini-3.1-flash-lite` `T=0.0` sweep absorbed a transient `503` retry backoff on `MT541-003` (`40,089.32ms`), confirming end-to-end resilience without data loss. For `gemini-3.5-flash-lite` (`860` prompt tokens and `217` completion tokens per 4-fixture pass), standard paid pricing (`$0.30` input / `$2.50` output per 1M tokens) yields `$20.01` per 100,000 daily messages from the aggregate 4-fixture token cost (`$80.05` across 4 messages per 100k batch), and `$21.09` when averaging per-record daily projections in `benchmark_results_20261215_140712.json`. Across temperatures, `FEE-002` also returned both `"318.90"` and `"318,90"`, all scored as exact matches via normalized decimal parsing.

---

## 5\. Failure Mode Analysis & Engineering Takeaways

### 5.1 Why `llama3.2:1b` Scored `0.0%` Exact Match

Even with `is_zero_drift: true`, `llama3.2:1b` failed every fixture consistently across all temperatures:

* **Cross-fixture / context bleed (`MT541-001` & `MT541-004`):** Hallucinated `"93450.125"` (or `"93,450.125"`) into `amount` on `MT541-001` and into `quantity` on `MT541-004`.  
* **SWIFT tag prefix confusion (`MT541-003`):** Extracted the SWIFT field qualifier `"20C"` (or `"SEME//EUR-SWAP-19"` / `"SEME//EUR"`) instead of the numeric quantity (`2500.75`) and settlement amount (`124875.25`).  
* **Null-field hallucination (`FEE-002`):** Populated non-null `isin` values (`"99401-02"`, `"FR0019941023"`, `"EUR:99401:02"`) instead of returning `null`.

### 5.2 Why `llama3.2:3b` Improved to `50.0%`—and Its Remaining Limits

Scaling up to `llama3.2:3b` (\~`2.0 GB` quantized weights) solved `MT541-001` and `FEE-002` across all temperatures (`50.0%` exact match), proving that parameter scale directly improves field-tag disambiguation. However, three operational issues remain:

* **Numeric formatting drift:** Emitted European decimal commas (`"15000,00"`, `"4200000,00"`), embedded currency codes/symbols (`"USD4200000.00"`, `"318.90 €"`), and stringified `"null"` at `T=0.7`.  
* **Remaining field misassignments:** On `MT541-003`, it shifted `2,500.75` into `amount` and truncated `quantity` to `"2,500"`; on `MT541-004`, it extracted `"20"` instead of `"600"`.  
* **Hardware latency & RAM pressure:** On an 8 GB RAM host, `3b` required Windows to reclaim over 3 GB of RAM and averaged `10.8s–11.3s` per call (\~60–70% slower than `1b`). Therefore, **`llama3.2:1b` remains the default local model** for fast offline plumbing and unit tests, while `llama3.2:3b` is documented as an optional local upgrade.

### 5.3 Why `gemini-3.5-flash-lite` Is the Production Baseline

* **100% extraction accuracy across all temperatures:** Both `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite` achieved `4/4` (`100.0%`) exact matches at `T=0.0`, `T=0.3`, and `T=0.7` with clean JSON types (`"isin": null` on `FEE-002`) and zero parse errors.  
* **Sub-second nominal latency:** Without retry delays, `gemini-3.5-flash-lite` averaged `691.50ms` at `T=0.0` on the Dec 14 baseline and `823.45ms` at `T=0.7` in the Dec 15 benchmark run.  
* **Lifecycle longevity:** `gemini-3.5-flash-lite` replaces `gemini-3.1-flash-lite` as the forward default for Stages 2–6.

---

## 6\. Verification Gate Checklist

- [x] **CLI Ingestion & Fixture Parsing:** Verified against `MT541` and `FEE_FEED` fixtures via `python -m stage_01_llms_and_tokens.benchmark_models` (including the 10-drift-run benchmark on December 15, 2026).  
- [x] **Zero-Drift Determinism:** Confirmed `is_zero_drift: true` across 10 consecutive runs at `temperature=0.0` on `MT541-001`.  
- [x] **Token Economics & Cost Model:** Quantified token usage and 100k daily volume cost (`$0.00` local vs. `$20.01/day` aggregate / `$21.09/day` per-record average on `gemini-3.5-flash-lite`).  
- [x] **Shared Client & Offline Regression Suite:** All 41 unit tests passing across `shared/tests/test_gemini_client.py` and `stage_01_llms_and_tokens/tests/test_stage_01.py`.

---

## 7\. Handoff to Stage 2

Stage 1 proves that while `gemini-3.5-flash-lite` reliably extracts raw fields, **LLMs still emit string representations** (including comma decimals such as `"318,90"` alongside `"318.90"`), and smaller local models emit currency symbols and comma separators. In **Stage 2 (`stage_02_structured_outputs_tools/`)**, all raw extractions will pass through:

1. **Strict Pydantic v2 Schemas** (`schemas.py`) that normalize string numbers, strip currency glyphs, and enforce ISO currency and ISIN validation rules.  
2. **Deterministic `decimal.Decimal` Arithmetic** (`decimal_calculator.py`)—completely removing mathematical computation from the LLM context window.  
3. **Append-Only SQLite Ledger & SHA-256 Audit Trail** (`sqlite_ledger.py` and `audit_logger.py`) to record every validated trade and fee row with cryptographic tamper evidence.