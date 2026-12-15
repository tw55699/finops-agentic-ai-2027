from __future__ import annotations

import pytest

from shared.gemini_client import (
    DEFAULT_GEMINI_MODEL,
    RatePacer,
    call_gemini_resilient,
    classify_gemini_error,
    extract_retry_delay_sec,
)


class TestRetryHelpers:
    @pytest.mark.parametrize(
        ("err_text", "expected"),
        [
            ("429 RESOURCE_EXHAUSTED, please retry in 33.7s", 33.7),
            ("{'retryDelay': '12s'}", 12.0),
            ("no retry hint here", None),
        ],
    )
    def test_extract_retry_delay_sec(self, err_text: str, expected: float | None) -> None:
        assert extract_retry_delay_sec(err_text) == expected

    @pytest.mark.parametrize(
        ("err_text", "expected_kind"),
        [
            ("HTTP 429 RESOURCE_EXHAUSTED", "rate_limit"),
            ("503 UNAVAILABLE: backend overloaded", "transient"),
            ("400 INVALID_ARGUMENT: bad field", "client_error"),
            ("CONFIG_ERROR: Missing GEMINI_API_KEY", "config_error"),
            ("unexpected glitch", "unknown"),
        ],
    )
    def test_classify_gemini_error(self, err_text: str, expected_kind: str) -> None:
        assert classify_gemini_error(err_text) == expected_kind


class TestRatePacer:
    def test_rate_pacer_enforces_minimum_interval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now = 100.0
        slept: list[float] = []

        def fake_monotonic() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            slept.append(seconds)
            now += seconds

        monkeypatch.setattr("shared.gemini_client.time.monotonic", fake_monotonic)
        monkeypatch.setattr("shared.gemini_client.time.sleep", fake_sleep)

        pacer = RatePacer(min_interval_sec=4.5)
        pacer.wait()
        assert slept == []

        now = 102.0
        pacer.wait()
        assert slept == [pytest.approx(2.5)]


class TestCallGeminiResilient:
    def test_uses_default_model_when_none_provided(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("GEMINI_MODEL", raising=False)
        seen_models: list[str] = []

        def fake_transport(**kwargs) -> tuple[str, int, int]:
            seen_models.append(kwargs["model"])
            return '{"ok": true}', 10, 4

        res = call_gemini_resilient("hello", transport_fn=fake_transport)
        assert res.error is None
        assert res.model == DEFAULT_GEMINI_MODEL
        assert seen_models == [DEFAULT_GEMINI_MODEL]

    def test_retries_on_429_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = 0
        slept: list[float] = []

        def fake_transport(**kwargs) -> tuple[str, int, int]:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise RuntimeError("429 RESOURCE_EXHAUSTED retry in 1.0s")
            return '{"ok": true}', 12, 5

        monkeypatch.setattr("shared.gemini_client.time.sleep", slept.append)

        res = call_gemini_resilient(
            "test prompt",
            model="gemini-3.5-flash-lite",
            max_retries=3,
            transport_fn=fake_transport,
        )

        assert res.error is None
        assert res.text == '{"ok": true}'
        assert res.attempts == 3
        assert len(slept) == 2

    def test_does_not_retry_on_400_client_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = 0
        slept: list[float] = []

        def fake_transport(**kwargs) -> tuple[str, int, int]:
            nonlocal calls
            calls += 1
            raise RuntimeError("400 INVALID_ARGUMENT: bad schema")

        monkeypatch.setattr("shared.gemini_client.time.sleep", slept.append)

        res = call_gemini_resilient(
            "test prompt",
            max_retries=3,
            transport_fn=fake_transport,
        )

        assert res.error is not None
        assert res.error_kind == "client_error"
        assert res.attempts == 1
        assert slept == []