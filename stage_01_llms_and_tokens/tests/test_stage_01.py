from __future__ import annotations

from decimal import Decimal
import json
from types import SimpleNamespace
import pytest

from data.synthetic_trades import get_fixtures
from stage_01_llms_and_tokens.benchmark_models import (
    CostRate,
    RatePacer,
    estimate_run_cost_usd,
    run_benchmark,
)
from stage_01_llms_and_tokens.fee_parser_zero_shot import (
    parse_financial_decimal,
    score_extraction,
)
from stage_01_llms_and_tokens.temperature_benchmarks import run_zero_drift_check


class TestParseFinancialDecimal:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("15000.00", Decimal("15000.00")),
            ("4200000.00", Decimal("4200000.00")),
            ("93450.125", Decimal("93450.125")),
            ("93,450.125", Decimal("93450.125")),
            ("4.250", Decimal("4.250")),
            ("10,000", Decimal("10000")),
            ("£1.250,00", Decimal("1250.00")),
            ("EUR124.875,25", Decimal("124875.25")),
            ("318,90", Decimal("318.90")),
            ("318.90", Decimal("318.90")),
            ("318.90 €", Decimal("318.90")),
            ("2.5M", Decimal("2.5")),
            ("1.2B", Decimal("1.2")),
            ("4.5K", Decimal("4.5")),
            ("20C", Decimal("20")),
        ],
    )
    def test_financial_string_parsing_behavior(self, raw: str, expected: Decimal) -> None:
        parsed = parse_financial_decimal(raw)
        assert isinstance(parsed, Decimal)
        assert parsed == expected

    @pytest.mark.parametrize("bad_input", [None, "", "N/A", "SEME", "abc"])
    def test_non_numeric_inputs_return_none(self, bad_input: str | None) -> None:
        assert parse_financial_decimal(bad_input) is None


class TestScoreExtraction:
    def test_exact_match_on_mt541_003_with_mixed_separators(self) -> None:
        fixtures = {f.trade_id: f for f in get_fixtures()}
        fixture = fixtures["MT541-003"]
        payload = {
            "quantity": "2,500.75",
            "amount": "EUR124.875,25",
            "currency": "EUR",
            "isin": "DE0007164600",
        }
        score = score_extraction(fixture, payload)
        assert score.exact_match is True
        assert score.quantity_ok is True
        assert score.amount_ok is True
        assert score.currency_ok is True
        assert score.isin_ok is True
        assert score.failure_reasons == []

    def test_exact_match_on_mt541_004_three_decimal_usd_amount(self) -> None:
        fixtures = {f.trade_id: f for f in get_fixtures()}
        fixture = fixtures["MT541-004"]
        payload = {
            "quantity": "600",
            "amount": "93450.125",
            "currency": "USD",
            "isin": "US0378331005",
        }
        score = score_extraction(fixture, payload)
        assert score.exact_match is True
        assert score.amount_ok is True
        assert score.failure_reasons == []

    def test_unexpected_isin_on_fee_002_is_flagged(self) -> None:
        fixtures = {f.trade_id: f for f in get_fixtures()}
        fixture = fixtures["FEE-002"]
        payload = {
            "quantity": "4.250",
            "amount": "318.90",
            "currency": "EUR",
            "isin": "99401",
        }
        score = score_extraction(fixture, payload)
        assert score.exact_match is False
        assert score.isin_ok is False
        assert any("isin" in reason for reason in score.failure_reasons)

    def test_missing_payload_fails_cleanly(self) -> None:
        fixture = get_fixtures()[0]
        score = score_extraction(fixture, None)
        assert score.exact_match is False
        assert score.failure_reasons == ["Missing or unparseable JSON payload"]


class TestDriftAndBenchmarkHelpers:
    def test_zero_drift_check_passes_when_outputs_identical(self) -> None:
        calls = 0

        def fake_complete(prompt: str, temp: float) -> tuple[str, int, int]:
            nonlocal calls
            calls += 1
            return '{"quantity": "15000.00"}', 100, 20

        report = run_zero_drift_check(
            model="test:model",
            fixture_id="MT541-001",
            prompt="sample prompt",
            complete_fn=fake_complete,
            runs=5,
        )
        assert calls == 5
        assert report.is_zero_drift is True
        assert len(report.unique_outputs) == 1

    def test_zero_drift_check_detects_variation(self) -> None:
        outputs = iter(['{"a": 1}', '{"a": 2}', '{"a": 1}'])

        def fake_complete(prompt: str, temp: float) -> tuple[str, int, int]:
            return next(outputs), 100, 20

        report = run_zero_drift_check(
            model="test:model",
            fixture_id="MT541-001",
            prompt="sample prompt",
            complete_fn=fake_complete,
            runs=3,
        )
        assert report.is_zero_drift is False
        assert len(report.unique_outputs) == 2

    def test_rate_pacer_enforces_minimum_interval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now = 100.0
        slept: list[float] = []

        def fake_monotonic() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            slept.append(seconds)
            now += seconds

        monkeypatch.setattr("stage_01_llms_and_tokens.benchmark_models.time.monotonic", fake_monotonic)
        monkeypatch.setattr("stage_01_llms_and_tokens.benchmark_models.time.sleep", fake_sleep)

        pacer = RatePacer(min_interval_sec=4.5)
        pacer.wait()
        assert slept == []

        now = 102.0
        pacer.wait()
        assert slept == [pytest.approx(2.5)]

    def test_estimate_run_cost_usd_local_is_zero_and_cloud_scales(self) -> None:
        rates = {"gemini": CostRate(input_per_1m_usd=0.25, output_per_1m_usd=1.50)}
        assert estimate_run_cost_usd("ollama", 1_000_000, 1_000_000, rates=rates) == 0.0
        assert estimate_run_cost_usd("gemini", 1_000_000, 0, rates=rates) == 0.25
        assert estimate_run_cost_usd("gemini", 0, 1_000_000, rates=rates) == 1.50

    def test_run_benchmark_with_mocked_provider_records_errors_and_summary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_ollama(fixture, model: str, temperature: float, keep_alive: int = 0):
            expected = {
                "quantity": str(fixture.expected_quantity),
                "amount": str(fixture.expected_amount),
                "currency": fixture.expected_currency,
                "isin": fixture.expected_isin,
            }
            return SimpleNamespace(
                raw_output=json.dumps(expected),
                parsed_json=expected,
                parse_error=None,
                latency_ms=12.5,
                prompt_tokens=150,
                completion_tokens=30,
            )

        monkeypatch.setattr(
            "stage_01_llms_and_tokens.benchmark_models.call_ollama_zero_shot",
            fake_ollama,
        )

        report = run_benchmark(
            providers=["ollama"],
            temperatures=(0.0,),
            drift_runs=2,
            daily_volume=100_000,
            gemini_min_interval_sec=0.0,
        )
        assert report["daily_volume_basis"] == 100_000
        assert report["zero_drift_checks"][0]["is_zero_drift"] is True
        summary_key = next(iter(report["summary"]))
        assert report["summary"][summary_key]["accuracy_pct"] == 100.0
        assert report["summary"][summary_key]["est_100k_daily_usd"] == 0.0