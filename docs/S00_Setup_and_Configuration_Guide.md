# Setup and Configuration Guide — `finops-agentic-ai-2027`

This guide documents everything needed to clone, configure, run, and test the **FinOps Agentic AI Master Plan (2027)** repository—starting from **Stage 1 (LLMs, Tokens, and Financial Determinism)**—on a local workstation (including low-memory Windows setups) or CI environment.

---

## 1\. Prerequisites & System Requirements

* **Operating System:** Windows 10/11 (PowerShell), macOS, or Linux.  
  * *8 GB RAM Note:* Local SLM benchmarking (`llama3.2:1b`) is tuned for constrained memory by unloading model weights immediately after inference (`OLLAMA_KEEP_ALIVE=0`).  
* **Python:** Python 3.11+ (tested with Python 3.13.x on Windows in `.venv`).  
* **Git:** Required to clone the repository and track stage commits.  
* **Ollama (for local inference):** Installed locally with the `llama3.2:1b` model pulled:

```
ollama pull llama3.2:1b
```

* **Google Gemini API Key (for cloud inference):** A valid API key from [Google AI Studio](https://aistudio.google.com/api-keys) (`GEMINI_API_KEY` or `GOOGLE_API_KEY`) with access to `gemini-3.5-flash-lite` (default cloud model; `$0.30` input / `$2.50` output per 1M tokens) or your selected Gemini model ID. Note that free-tier accounts have strict daily request limits (such as 20 requests/day per model), while Tier 1 pay-as-you-go projects avoid a static daily request cap.

---

## 2\. Clone & Virtual Environment Setup

Run the following commands in PowerShell from your workspace directory:

```
git clone <your-github-repo-url> finops-agentic-ai-2027
cd finops-agentic-ai-2027

# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Upgrade pip and install dependencies
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install google-genai pytest
```

> **Tip:** Always invoke Python and `pytest` via `python -m ...` (for example, `python -m pytest`) so you explicitly execute the `.venv` interpreter rather than a global or missing `PATH` entry point. Project root discovery (`rootdir`) is anchored at `.` (`finops-agentic-ai-2027`) so `shared/` and stage modules import cleanly.

---

## 3\. Environment Variables & Configuration

Set environment variables in your active PowerShell session before running scripts:

```
# 1. Local Ollama memory management (unloads weights after each call)
$env:OLLAMA_KEEP_ALIVE = "0"

# 2. Gemini authentication & model selection
$env:GEMINI_API_KEY = "YOUR_REAL_GEMINI_API_KEY"
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
```

### Checking Configuration in PowerShell

```
# Verify session and user environment variables
Write-Host "Session GEMINI_MODEL: $env:GEMINI_MODEL"
Write-Host "User GEMINI_MODEL: $([Environment]::GetEnvironmentVariable('GEMINI_MODEL', 'User'))"

# Verify effective model resolved by Python
python -c "import os; from shared.gemini_client import DEFAULT_GEMINI_MODEL; print('Effective model:', os.getenv('GEMINI_MODEL', DEFAULT_GEMINI_MODEL))"
```

### Security & `.gitignore` Hygiene

* Never commit API keys or `.env` files to GitHub.  
* Ensure `.venv/`, `__pycache__/`, `.pytest_cache/`, local model weights, and generated benchmark outputs (`stage_01_llms_and_tokens/results/*.json`) are excluded in `.gitignore` unless intentionally archived.

---

## 4\. Verifying Connectivity (Local & Cloud)

### Test Gemini Connectivity

```
python -c "import os; from google import genai; client = genai.Client(api_key=os.getenv('GEMINI_API_KEY') or os.getenv('GOOGLE_API_KEY')); resp = client.models.generate_content(model=os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite'), contents='Reply with OK'); print('Text:', resp.text.strip(), '| Model version:', getattr(resp, 'model_version', 'unknown'))"
```

### Test Local Ollama Daemon

```
ollama list
```

---

## 5\. Running Stage 1 Benchmarks

Run the side-by-side local (`ollama:llama3.2:1b`) vs. cloud (`gemini:gemini-3.5-flash-lite`) benchmark from the repository root:

```
$env:OLLAMA_KEEP_ALIVE = "0"
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
python -m stage_01_llms_and_tokens.benchmark_models --providers ollama gemini --ollama-model llama3.2:1b --gemini-model gemini-3.5-flash-lite --drift-runs 10
```

You can also run a single provider or quick drift check (such as `--providers gemini --drift-runs 1`).

What this executes:

1. Runs a zero-drift check (`--drift-runs`, default `10`) on a baseline fixture (`MT541-001`) for each configured provider.  
2. Sweeps across temperatures (`0.0`, `0.3`, `0.7`) over synthetic trade/fee fixtures (`MT541-*` and `FEE-*`) using resilient retry/backoff handling (`60.0s` cap) for transient `429` and `503` responses via `shared/gemini_client.py`.  
3. Records exact accuracy, latency (`ms`), token counts, and projected 100,000-confirmation daily cost estimates to `stage_01_llms_and_tokens/results/`.

---

## 6\. Running Unit & Regression Tests

Execute the combined shared Gemini client and Stage 1 test suites offline (41 tests total using mocks so no live API quota or Ollama daemon is required):

```
python -m pytest shared/tests/test_gemini_client.py stage_01_llms_and_tokens/tests/test_stage_01.py -v
```

---

## 7\. Git Workflow & Troubleshooting

* **Commit convention:** Use stage-scoped conventional commits such as `feat(s01): ...` and `test(s01): ...`.  
* **`No module named 'google'`:** Install `google-genai` inside the active `.venv` (`python -m pip install google-genai`).  
* **`400 INVALID_ARGUMENT` (`API_KEY_INVALID`):** Confirm `$env:GEMINI_API_KEY` (or `$env:GOOGLE_API_KEY`) is non-empty, free of extra quotes or trailing spaces, and enabled for the Generative Language API.  
* **`429 RESOURCE_EXHAUSTED` / `503 UNAVAILABLE`:** Free-tier daily request caps or temporary upstream load spikes can interrupt multi-temperature sweeps; retry/backoff handles transient `429` and `503` errors up to the configured retry cap, and you can inspect the saved JSON file in `stage_01_llms_and_tokens/results/` to audit per-call `parse_error` and token metrics.