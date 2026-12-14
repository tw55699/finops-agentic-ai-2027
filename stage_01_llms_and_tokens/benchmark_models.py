from __future__ import annotations

import argparse
import json
import os
import random
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from data.synthetic_trades import TradeSnippet, get_fixtures
from stage_01_llms_and_tokens.fee_parser_zero_shot import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OLLAMA_MODEL,
    ModelCallResult,
    call_gemini_zero_shot,
    call_ollama_zero_shot,
    score_extraction,
)
from stage_01_llms_and_tokens.temperature_benchmarks import TEMPERATURES, run_zero_drift_check

OUTPUT_DIR = Path(__file__).resolve().parent / "results"


@dataclass(frozen=True)
class CostRate:
    input_per_1m_usd: float
    output_per_1m_usd: float


# Configurable illustrative rate card ($ per 1M tokens); local is $0.00 API cost
DEFAULT_RATES: dict[str, CostRate] = {
    "ollama": CostRate(input_per_1m_usd=0.0, output_per_1m_usd=0.0),
    "gemini": CostRate(input_per_1m_usd=0.25, output_per_1m_usd=1.50),
}


class RatePacer:
    """Enforces a minimum gap between calls so bursts stay under RPM limits."""

    def __init__(self, min_interval_sec: float) -> None:
        self.min_interval_sec = max(0.0, min_interval_sec)
        self._last_call_monotonic: float | None = None

    def wait(self) -> None:
        if self.min_interval_sec <= 0.0:
            return
        now = time.monotonic()
        if self._last_call_monotonic is not None:
            elapsed = now - self._last_call_monotonic
            remaining = self.min_interval_sec - elapsed
            if remaining > 0:
                time.sleep(remaining)
        self._last_call_monotonic = time.monotonic()


def _extract_retry_delay_sec(err_text: str) -> float | None:
    """Pulls retry delay (e.g. '33.7s' or 'retryDelay': '33s') from 429 text if present."""
    match = re.search(
        r"(?:retry in|retryDelay[\"']?\s*[:=]\s*[\"']?)(\d+(?:\.\d+)?)s",
        err_text,
        re.IGNORECASE,
    )
    if not match:
        return None
    return float(match.group(1))


def call_gemini_resilient(
    fixture: TradeSnippet,
    model: str,
    temperature: float,
    pacer: RatePacer,
    max_retries: int = 3,
    base_backoff_sec: float = 8.0,
    max_retry_delay_sec: float = 60.0,
) -> ModelCallResult:
    """Calls Gemini with rate pacing and retry/backoff on transient 429 and 503 errors."""
    last_result: ModelCallResult | None = None
    for attempt in range(max_retries + 1):
        pacer.wait()
        result = call_gemini_zero_shot(fixture, model=model, temperature=temperature)
        last_result = result

        err_msg = result.parse_error or ""
        is_retryable = any(
            token in err_msg
            for token in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE")
        )
        if not is_retryable or attempt == max_retries:
            return result

        hinted_wait = _extract_retry_delay_sec(err_msg)
        jitter = random.uniform(0.5, 2.0)
        base_wait = hinted_wait if hinted_wait is not None else base_backoff_sec * (2**attempt)
        sleep_for = min(base_wait, max_retry_delay_sec) + jitter
        print(
            f"[retry backoff] model={model} fixture={fixture.trade_id} T={temperature} "
            f"attempt={attempt + 1}/{max_retries} -> sleeping {sleep_for:.1f}s"
        )
        time.sleep(sleep_for)

    assert last_result is not None
    return last_result


def estimate_run_cost_usd(
    provider: str,
    prompt_tokens: int,
    completion_tokens: int,
    rates: dict[str, CostRate] = DEFAULT_RATES,
) -> float:
    rate = rates.get(provider, CostRate(0.0, 0.0))
    cost = (prompt_tokens / 1_000_000) * rate.input_per_1m_usd + (
        completion_tokens / 1_000_000
    ) * rate.output_per_1m_usd
    return round(cost, 8)


def run_benchmark(
    providers: list[str],
    ollama_model: str = DEFAULT_OLLAMA_MODEL,
    gemini_model: str = DEFAULT_GEMINI_MODEL,
    temperatures: tuple[float, ...] = TEMPERATURES,
    drift_runs: int = 10,
    daily_volume: int = 100_000,
    gemini_min_interval_sec: float = 4.5,
    gemini_max_retries: int = 3,
) -> dict:
    fixtures = get_fixtures()
    records: list[dict] = []
    drift_reports: list[dict] = []
    gemini_pacer = RatePacer(min_interval_sec=gemini_min_interval_sec)

    for provider in providers:
        model_name = ollama_model if provider == "ollama" else gemini_model

        # 1. Zero-drift check on first fixture at temperature=0.0
        target_fixture = fixtures[0]
        if provider == "ollama":
            def _drift_fn(prompt: str, temp: float, f=target_fixture) -> tuple[str, int, int]:
                res = call_ollama_zero_shot(f, model=model_name, temperature=temp, keep_alive=0)
                return res.raw_output, res.prompt_tokens, res.completion_tokens
        else:
            def _drift_fn(prompt: str, temp: float, f=target_fixture) -> tuple[str, int, int]:
                res = call_gemini_resilient(
                    f,
                    model=model_name,
                    temperature=temp,
                    pacer=gemini_pacer,
                    max_retries=gemini_max_retries,
                )
                return res.raw_output, res.prompt_tokens, res.completion_tokens

        drift = run_zero_drift_check(
            model=f"{provider}:{model_name}",
            fixture_id=target_fixture.trade_id,
            prompt=target_fixture.raw_text,
            complete_fn=_drift_fn,
            runs=drift_runs,
        )
        drift_reports.append(asdict(drift))

        # 2. Temperature sweep across all fixtures
        for temp in temperatures:
            for fixture in fixtures:
                call_res = (
                    call_ollama_zero_shot(fixture, model=model_name, temperature=temp, keep_alive=0)
                    if provider == "ollama"
                    else call_gemini_resilient(
                        fixture,
                        model=model_name,
                        temperature=temp,
                        pacer=gemini_pacer,
                        max_retries=gemini_max_retries,
                    )
                )
                score = score_extraction(fixture, call_res.parsed_json)
                run_cost = estimate_run_cost_usd(
                    provider, call_res.prompt_tokens, call_res.completion_tokens
                )
                projected_daily_cost = round(run_cost * daily_volume, 2)

                records.append(
                    {
                        "provider": provider,
                        "model": model_name,
                        "fixture_id": fixture.trade_id,
                        "message_type": fixture.message_type,
                        "temperature": temp,
                        "latency_ms": call_res.latency_ms,
                        "prompt_tokens": call_res.prompt_tokens,
                        "completion_tokens": call_res.completion_tokens,
                        "estimated_call_cost_usd": run_cost,
                        "projected_daily_cost_usd": projected_daily_cost,
                        "exact_match": score.exact_match,
                        "quantity_ok": score.quantity_ok,
                        "amount_ok": score.amount_ok,
                        "currency_ok": score.currency_ok,
                        "isin_ok": score.isin_ok,
                        "failure_reasons": score.failure_reasons,
                        "parse_error": call_res.parse_error,
                        "raw_output": call_res.raw_output,
                    }
                )

    summary_by_group: dict[str, dict] = {}
    for rec in records:
        key = f"{rec['provider']}:{rec['model']} @ T={rec['temperature']}"
        grp = summary_by_group.setdefault(
            key,
            {
                "count": 0,
                "exact_matches": 0,
                "total_latency_ms": 0.0,
                "total_prompt_tokens": 0,
                "total_completion_tokens": 0,
                "total_call_cost_usd": 0.0,
            },
        )
        grp["count"] += 1
        grp["exact_matches"] += int(rec["exact_match"])
        grp["total_latency_ms"] += rec["latency_ms"]
        grp["total_prompt_tokens"] += rec["prompt_tokens"]
        grp["total_completion_tokens"] += rec["completion_tokens"]
        grp["total_call_cost_usd"] = round(grp["total_call_cost_usd"] + rec["estimated_call_cost_usd"], 8)

    for key, grp in summary_by_group.items():
        n = max(1, grp["count"])
        grp["accuracy_pct"] = round((grp["exact_matches"] / n) * 100, 2)
        grp["avg_latency_ms"] = round(grp["total_latency_ms"] / n, 2)
        avg_tokens_per_msg = (grp["total_prompt_tokens"] + grp["total_completion_tokens"]) / n
        provider_name = key.split(":", 1)[0]
        rate = DEFAULT_RATES.get(provider_name, CostRate(0.0, 0.0))
        grp["est_100k_daily_usd"] = round(
            (
                (grp["total_prompt_tokens"] / n * daily_volume / 1_000_000) * rate.input_per_1m_usd
                + (grp["total_completion_tokens"] / n * daily_volume / 1_000_000)
                * rate.output_per_1m_usd
            ),
            2,
        )
        grp["avg_tokens_per_msg"] = round(avg_tokens_per_msg, 1)

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "daily_volume_basis": daily_volume,
        "ollama_keep_alive_env": os.getenv("OLLAMA_KEEP_ALIVE", "<unset>"),
        "zero_drift_checks": drift_reports,
        "summary": summary_by_group,
        "records": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 1 Local vs Cloud Benchmark Runner")
    parser.add_argument(
        "--providers",
        nargs="+",
        default=["ollama", "gemini"],
        choices=["ollama", "gemini"],
        help="Providers to benchmark",
    )
    parser.add_argument("--ollama-model", default=DEFAULT_OLLAMA_MODEL)
    parser.add_argument("--gemini-model", default=os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL))
    parser.add_argument("--drift-runs", type=int, default=10)
    parser.add_argument("--daily-volume", type=int, default=100_000)
    parser.add_argument(
        "--gemini-min-interval",
        type=float,
        default=4.5,
        help="Minimum seconds between Gemini API calls (4.5s ~= 13.3 RPM)",
    )
    parser.add_argument(
        "--gemini-max-retries",
        type=int,
        default=3,
        help="Retries on 429 rate-limit responses",
    )
    args = parser.parse_args()

    os.environ.setdefault("OLLAMA_KEEP_ALIVE", "0")
    report = run_benchmark(
        providers=args.providers,
        ollama_model=args.ollama_model,
        gemini_model=args.gemini_model,
        drift_runs=args.drift_runs,
        daily_volume=args.daily_volume,
        gemini_min_interval_sec=args.gemini_min_interval,
        gemini_max_retries=args.gemini_max_retries,
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = OUTPUT_DIR / f"benchmark_results_{stamp}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Saved Stage 1 benchmark report to: {out_path}")
    for d in report["zero_drift_checks"]:
        print(f"Zero-Drift [{d['model']}] fixture={d['fixture_id']} runs={d['runs']} -> {d['is_zero_drift']}")
    for k, s in report["summary"].items():
        print(
            f"{k}: acc={s['accuracy_pct']}% ({s['exact_matches']}/{s['count']}) "
            f"avg_lat={s['avg_latency_ms']}ms avg_tok={s['avg_tokens_per_msg']} "
            f"100k_daily=${s['est_100k_daily_usd']}"
        )


if __name__ == "__main__":
    main()