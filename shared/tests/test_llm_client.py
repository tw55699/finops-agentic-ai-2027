from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from shared import llm_client


def test_call_gemini_resilient_success_and_decimal_cost(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(llm_client, "_LAST_CALL_BY_MODEL", {})
    monkeypatch.setattr(llm_client.time, "sleep", lambda _: None)

    cfg_file = tmp_path / "model_routing.yaml"
    cfg_file.write_text(
        """
guardrails:
  max_retries_per_model: 1
  retry_backoff_seconds: 0.1
  min_call_spacing_seconds:
    gemini-3.5-flash-lite: 4.2
pricing_usd_per_1m_tokens:
  gemini-3.5-flash-lite:
    input: 0.30
    output: 2.50
roles:
  fast_extract:
    primary_model: gemini-3.5-flash-lite
    fallbacks: []
    temperature: 0.0
    max_output_tokens: 1024
""",
        encoding="utf-8",
    )

    fake_response = SimpleNamespace(
        text='{"isin": "US0378331005"}',
        usage_metadata=SimpleNamespace(
            prompt_token_count=1000,
            candidates_token_count=200,
        ),
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = fake_response

    text, telemetry = llm_client.call_gemini_resilient(
        prompt="Extract ISIN",
        role="fast_extract",
        config_path=str(cfg_file),
        client=mock_client,
    )

    expected_cost = (Decimal(1000) * Decimal("0.30") / Decimal("1000000")) + (
        Decimal(200) * Decimal("2.50") / Decimal("1000000")
    )
    expected_cost_str = str(expected_cost.quantize(Decimal("0.00000001")))

    assert text == '{"isin": "US0378331005"}'
    assert telemetry["role_requested"] == "fast_extract"
    assert telemetry["model_used"] == "gemini-3.5-flash-lite"
    assert telemetry["prompt_tokens"] == 1000
    assert telemetry["output_tokens"] == 200
    assert telemetry["estimated_cost_usd"] == expected_cost_str
    assert isinstance(telemetry["latency_ms"], float)
    mock_client.models.generate_content.assert_called_once()


def test_call_gemini_resilient_falls_back_on_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(llm_client, "_LAST_CALL_BY_MODEL", {})
    monkeypatch.setattr(llm_client.time, "sleep", lambda _: None)

    cfg_file = tmp_path / "model_routing.yaml"
    cfg_file.write_text(
        """
guardrails:
  max_retries_per_model: 0
  retry_backoff_seconds: 0.0
roles:
  fast_extract:
    primary_model: gemini-3.5-flash-lite
    fallbacks:
      - gemini-3.1-flash-lite-preview
""",
        encoding="utf-8",
    )

    fallback_response = SimpleNamespace(
        text="ok-from-fallback",
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=50),
    )

    def side_effect(model: str, contents: str, config: object):
        if model == "gemini-3.5-flash-lite":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return fallback_response

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = side_effect

    text, telemetry = llm_client.call_gemini_resilient(
        prompt="Parse record",
        role="fast_extract",
        config_path=str(cfg_file),
        client=mock_client,
    )

    assert text == "ok-from-fallback"
    assert telemetry["model_used"] == "gemini-3.1-flash-lite-preview"
    assert mock_client.models.generate_content.call_count == 2


def test_call_gemini_resilient_unknown_role_raises(tmp_path) -> None:
    cfg_file = tmp_path / "model_routing.yaml"
    cfg_file.write_text("roles:\n  fast_extract:\n    primary_model: gemini-3.5-flash-lite\n", encoding="utf-8")

    with pytest.raises(KeyError):
        llm_client.call_gemini_resilient(
            prompt="Test",
            role="nonexistent_role",
            config_path=str(cfg_file),
            client=MagicMock(),
        )


def test_call_gemini_resilient_all_models_fail_raises_runtime_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(llm_client, "_LAST_CALL_BY_MODEL", {})
    monkeypatch.setattr(llm_client.time, "sleep", lambda _: None)

    cfg_file = tmp_path / "model_routing.yaml"
    cfg_file.write_text(
        """
guardrails:
  max_retries_per_model: 1
  retry_backoff_seconds: 0.0
roles:
  fast_extract:
    primary_model: gemini-3.5-flash-lite
    fallbacks:
      - gemini-3.1-flash-lite-preview
""",
        encoding="utf-8",
    )

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = RuntimeError("503 UNAVAILABLE")

    with pytest.raises(RuntimeError) as exc_info:
        llm_client.call_gemini_resilient(
            prompt="Test",
            role="fast_extract",
            config_path=str(cfg_file),
            client=mock_client,
        )

    assert "All candidate models failed" in str(exc_info.value)