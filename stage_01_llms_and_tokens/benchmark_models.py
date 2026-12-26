from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from data.synthetic_trades import TradeSnippet, get_fixtures
from shared.gemini_client import RatePacer
from stage_01_llms_and_tokens.fee_parser_zero_shot import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OLLAMA_MODEL,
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
    "gemini": CostRate(input_per_1m_usd=0.30, output_per_1m_usd=2.50),
}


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


def _invoke_provider(
    provider: str,
    fixture: TradeSnippet,
    model_name: str,
    temperature: float,
    gemini_pacer: RatePacer,
    gemini_max_retries: int,
):
    if provider == "ollama":
        return call_ollama_zero_shot(
            fixture,
            model=model_name,
            temperature=temperature,
            keep_alive=0,
        )
    return call_gemini_zero_shot(
        fixture,
        model=model_name,
        temperature=temperature,
        pacer=gemini_pacer,
        max_retries=gemini_max_retries,
    )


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

        def _drift_fn(
            prompt: str,
            temp: float,
            prov: str = provider,
            m_name: str = model_name,
            f: TradeSnippet = target_fixture,
        ) -> tuple[str, int, int]:
            _ = prompt  # Prompt is already encapsulated inside `f`
            res = _invoke_provider(
                prov,
                f,
                m_name,
                temp,
                gemini_pacer=gemini_pacer,
                gemini_max_retries=gemini_max_retries,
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
                call_res = _invoke_provider(
                    provider,
                    fixture,
                    model_name,
                    temp,
                    gemini_pacer=gemini_pacer,
                    gemini_max_retries=gemini_max_retries,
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
        grp["total_call_cost_usd"] = round(
            grp["total_call_cost_usd"] + rec["estimated_call_cost_usd"], 8
        )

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
    t0 = time.perf_counter()
    report = run_benchmark(
        providers=args.providers,
        ollama_model=args.ollama_model,
        gemini_model=args.gemini_model,
        drift_runs=args.drift_runs,
        daily_volume=args.daily_volume,
        gemini_min_interval_sec=args.gemini_min_interval,
        gemini_max_retries=args.gemini_max_retries,
    )
    total_elapsed_sec = round(time.perf_counter() - t0, 2)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = OUTPUT_DIR / f"benchmark_results_{stamp}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Saved Stage 1 benchmark report to: {out_path} (total runtime: {total_elapsed_sec}s)")
    for d in report["zero_drift_checks"]:
        print(
            f"Zero-Drift [{d['model']}] fixture={d['fixture_id']} "
            f"runs={d['runs']} -> {d['is_zero_drift']}"
        )
    for k, s in report["summary"].items():
        print(
            f"{k}: acc={s['accuracy_pct']}% ({s['exact_matches']}/{s['count']}) "
            f"avg_lat={s['avg_latency_ms']}ms avg_tok={s['avg_tokens_per_msg']} "
            f"100k_daily=${s['est_100k_daily_usd']}"
        )


if __name__ == "__main__":
    main()