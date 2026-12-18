from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

from pydantic import ValidationError
import pytest

from shared import llm_client
from stage_02_structured_outputs_tools import (
    AuditLogger,
    LlmTelemetry,
    SqliteLedger,
    TradeRecord,
    compute_bps_delta,
    compute_gross_settlement,
    convert_fx_exact,
    parse_exact_decimal,
    quantize_money,
)


def _validate_and_log_trade(
    logger: AuditLogger,
    raw_payload: dict[str, object],
    *,
    event_type: str = "TRADE_VALIDATED",
    fx_rate: Decimal | None = None,
    baseline_amount: Decimal | None = None,
    telemetry: LlmTelemetry | None = None,
) -> tuple[bool, str]:
    try:
        trade = TradeRecord.model_validate(raw_payload)
    except ValidationError as exc:
        entry_hash = logger.log_event(
            "SCHEMA_VALIDATION_FAILED",
            extra={
                "event_attempted": event_type,
                "error_count": str(exc.error_count()),
            },
        )
        return False, entry_hash

    net_settlement = compute_gross_settlement(
        trade.quantity, trade.unit_price, trade.fee_amount
    )
    extra: dict[str, object] = {
        "computed_net_settlement": str(net_settlement),
    }

    if fx_rate is not None:
        extra["fx_converted_amount"] = str(convert_fx_exact(net_settlement, fx_rate))
        extra["fx_rate"] = str(fx_rate)

    if baseline_amount is not None:
        extra["bps_delta"] = str(compute_bps_delta(net_settlement, baseline_amount))

    entry_hash = logger.log_event(
        event_type,
        trade=trade,
        telemetry=telemetry,
        extra=extra,
    )
    return True, entry_hash


def _assert_append_only_enforced(ledger: SqliteLedger) -> bool:
    update_blocked = False
    delete_blocked = False

    try:
        ledger.conn.execute("UPDATE audit_ledger SET event_type = 'BLOCKED' WHERE id = 1")
    except sqlite3.DatabaseError:
        update_blocked = True

    try:
        ledger.conn.execute("DELETE FROM audit_ledger WHERE id = 1")
    except sqlite3.DatabaseError:
        delete_blocked = True

    return update_blocked and delete_blocked


def _run_stage_02_checks(db_path: str | Path) -> dict[str, object]:
    ledger = SqliteLedger(db_path)
    logger = AuditLogger(ledger)

    valid_ok, valid_hash = _validate_and_log_trade(
        logger,
        {
            "trade_id": "CHK-0530-01",
            "message_type": "MT541",
            "currency": "usd",
            "isin": "US88160R1014",
            "quantity": "15000",
            "unit_price": "280.00",
            "fee_amount": "0.00",
        },
        event_type="STAGE2_CHECK_TRADE",
        fx_rate=Decimal("1.00"),
        baseline_amount=Decimal("4195800.00"),
    )

    bad_ok, bad_hash = _validate_and_log_trade(
        logger,
        {
            "trade_id": "CHK-BAD-01",
            "message_type": "MT541",
            "currency": "USD",
            "quantity": 12.5,
            "unit_price": "100.00",
        },
    )

    chain_ok, chain_reason = logger.verify_integrity()
    triggers_ok = _assert_append_only_enforced(ledger)

    return {
        "db_path": str(db_path),
        "valid_trade_logged": valid_ok,
        "valid_entry_hash": valid_hash,
        "invalid_trade_rejected": (not bad_ok) and bool(bad_hash),
        "hash_chain_valid": chain_ok,
        "hash_chain_reason": chain_reason,
        "append_only_enforced": triggers_ok,
    }


class TestDecimalCalculator:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("15000.00", Decimal("15000.00")),
            (" 42.50 ", Decimal("42.50")),
            (100, Decimal("100")),
            (Decimal("93450.125"), Decimal("93450.125")),
        ],
    )
    def test_parse_exact_decimal_valid_inputs(
        self, raw: object, expected: Decimal
    ) -> None:
        parsed = parse_exact_decimal(raw, field_name="amount")
        assert isinstance(parsed, Decimal)
        assert parsed == expected

    @pytest.mark.parametrize("bad_raw", [15.5, True, False, "", "   ", "abc", None])
    def test_parse_exact_decimal_rejects_floats_bools_and_invalid_values(
        self, bad_raw: object
    ) -> None:
        with pytest.raises(ValueError):
            parse_exact_decimal(bad_raw, field_name="amount")

    def test_quantize_money_uses_round_half_up(self) -> None:
        assert quantize_money(Decimal("1.005")) == Decimal("1.01")
        assert quantize_money(Decimal("1.004")) == Decimal("1.00")

    def test_compute_gross_settlement_exact_math(self) -> None:
        net = compute_gross_settlement(
            Decimal("100"), Decimal("12.345"), Decimal("1.50")
        )
        assert net == Decimal("1236.00")

    def test_convert_fx_exact_and_non_positive_rate_guard(self) -> None:
        assert convert_fx_exact(Decimal("100.00"), Decimal("1.105")) == Decimal("110.50")
        with pytest.raises(ValueError, match="fx_rate"):
            convert_fx_exact(Decimal("100.00"), Decimal("0"))
        with pytest.raises(ValueError, match="fx_rate"):
            convert_fx_exact(Decimal("-100.00"), Decimal("-1.25"))

    def test_compute_bps_delta_and_zero_expected_guard(self) -> None:
        assert compute_bps_delta(Decimal("100.25"), Decimal("100.00")) == Decimal("25.00")
        with pytest.raises(ValueError, match="expected"):
            compute_bps_delta(Decimal("100.00"), Decimal("0"))


class TestSchemas:
    def test_trade_record_normalizes_currency_and_computes_settlement(self) -> None:
        trade = TradeRecord(
            trade_id="TRD-001",
            message_type="MT541",
            currency="eur",
            isin="US5949181045",
            quantity="50",
            unit_price="19.995",
            fee_amount="2.50",
        )
        assert trade.currency == "EUR"
        assert trade.settlement_amount == Decimal("1002.25")

    def test_trade_record_rejects_float_and_extra_fields(self) -> None:
        with pytest.raises(ValidationError):
            TradeRecord(
                trade_id="TRD-002",
                message_type="MT543",
                currency="USD",
                quantity=10.5,
                unit_price="100.00",
            )

        with pytest.raises(ValidationError):
            TradeRecord(
                trade_id="TRD-003",
                message_type="FEE_FEED",
                currency="GBP",
                quantity="10",
                unit_price="100.00",
                unexpected_field="boom",
            )

    def test_llm_telemetry_totals_and_cost(self) -> None:
        telemetry = LlmTelemetry(
            provider="gemini",
            model="gemini-2.5-flash",
            prompt_tokens=500_000,
            completion_tokens=100_000,
            input_cost_per_1m_usd="0.30",
            output_cost_per_1m_usd="2.50",
            latency_ms="142.5",
        )
        assert telemetry.total_tokens == 600_000
        assert telemetry.estimated_cost_usd == Decimal("0.400000")


class TestSqliteLedgerAndAuditLogger:
    def test_hash_chain_integrity_and_append_only_triggers(self) -> None:
        ledger = SqliteLedger(":memory:")
        logger = AuditLogger(ledger)
        trade = TradeRecord(
            trade_id="TRD-100",
            message_type="MT541",
            currency="USD",
            quantity="10",
            unit_price="25.00",
            fee_amount="1.00",
        )
        telemetry = LlmTelemetry(
            provider="ollama",
            model="qwen2.5:7b",
            prompt_tokens=200,
            completion_tokens=50,
            input_cost_per_1m_usd="0",
            output_cost_per_1m_usd="0",
            latency_ms="18.2",
        )

        logger.log_event(
            "TRADE_VALIDATED",
            trade=trade,
            extra={"source": "unit_test"},
            created_at_utc="2026-12-17T14:00:00+00:00",
        )
        logger.log_event(
            "LLM_TELEMETRY",
            telemetry=telemetry,
            created_at_utc="2026-12-17T14:00:01+00:00",
        )

        ok, reason = logger.verify_integrity()
        assert ok is True
        assert reason is None
        assert _assert_append_only_enforced(ledger) is True

    def test_verify_integrity_catches_corrupted_row(self) -> None:
        ledger = SqliteLedger(":memory:")
        ledger.insert_entry(
            created_at_utc="2026-12-17T14:00:00+00:00",
            event_type="STEP_1",
            payload_json=json.dumps({"ok": True}, sort_keys=True),
        )
        ledger.insert_entry(
            created_at_utc="2026-12-17T14:00:01+00:00",
            event_type="STEP_2",
            payload_json=json.dumps({"ok": True}, sort_keys=True),
        )

        ledger.conn.execute("DROP TRIGGER prevent_audit_update")
        ledger.conn.execute(
            "UPDATE audit_ledger SET payload_json = '{\"ok\":false}' WHERE id = 1"
        )

        ok, reason = ledger.verify_integrity()
        assert ok is False
        assert reason is not None
        assert "id=1" in reason


class TestLedgerChecks:
    def test_validate_and_log_trade_valid_and_invalid(self) -> None:
        logger = AuditLogger(SqliteLedger(":memory:"))

        valid_ok, valid_hash = _validate_and_log_trade(
            logger,
            {
                "trade_id": "CHK-0530-01",
                "message_type": "MT541",
                "currency": "usd",
                "isin": "US88160R1014",
                "quantity": "15000",
                "unit_price": "280.00",
                "fee_amount": "0.00",
            },
            event_type="STAGE2_CHECK_TRADE",
            fx_rate=Decimal("1.00"),
            baseline_amount=Decimal("4195800.00"),
        )
        assert valid_ok is True
        assert isinstance(valid_hash, str) and len(valid_hash) == 64

        bad_ok, bad_hash = _validate_and_log_trade(
            logger,
            {
                "trade_id": "CHK-BAD-01",
                "message_type": "MT541",
                "currency": "USD",
                "quantity": 12.5,
                "unit_price": "100.00",
            },
        )
        assert bad_ok is False
        assert isinstance(bad_hash, str) and len(bad_hash) == 64

        chain_ok, chain_reason = logger.verify_integrity()
        assert chain_ok is True
        assert chain_reason is None

    def test_run_stage_02_checks_on_isolated_temp_db(self, tmp_path: Path) -> None:
        temp_db = tmp_path / "stage02_check.db"
        summary = _run_stage_02_checks(temp_db)

        assert summary["db_path"] == str(temp_db)
        assert summary["valid_trade_logged"] is True
        assert summary["invalid_trade_rejected"] is True
        assert summary["hash_chain_valid"] is True
        assert summary["hash_chain_reason"] is None
        assert summary["append_only_enforced"] is True


class TestGeminiTelemetryLogging:
    def test_every_call_logs_telemetry_including_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(llm_client, "_LAST_CALL_BY_MODEL", {})
        monkeypatch.setattr(llm_client.time, "sleep", lambda _: None)

        cfg_file = tmp_path / "model_routing.yaml"
        cfg_file.write_text(
            """
guardrails:
  max_retries_per_model: 0
  retry_backoff_seconds: 0.0
pricing_usd_per_1m_tokens:
  gemini-3.5-flash-lite:
    input: 0.30
    output: 2.50
  gemini-3.1-flash-lite-preview:
    input: 0.30
    output: 2.50
roles:
  fast_extract:
    primary_model: gemini-3.5-flash-lite
    fallbacks:
      - gemini-3.1-flash-lite-preview
""",
            encoding="utf-8",
        )

        ledger = SqliteLedger(":memory:")
        logger = AuditLogger(ledger)

        primary_resp = SimpleNamespace(
            text="primary-result",
            usage_metadata=SimpleNamespace(
                prompt_token_count=1000, candidates_token_count=200
            ),
        )
        fallback_resp = SimpleNamespace(
            text="fallback-result",
            usage_metadata=SimpleNamespace(
                prompt_token_count=500, candidates_token_count=100
            ),
        )

        call_num = 0

        def side_effect(model: str, contents: str, config: object):
            nonlocal call_num
            call_num += 1
            if call_num == 2 and model == "gemini-3.5-flash-lite":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return fallback_resp if model == "gemini-3.1-flash-lite-preview" else primary_resp

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = side_effect

        t1, tel1, h1 = logger.call_gemini_and_log(
            prompt="Prompt 1",
            role="fast_extract",
            config_path=str(cfg_file),
            client=mock_client,
            created_at_utc="2026-12-18T00:00:01+00:00",
        )
        t2, tel2, h2 = logger.call_gemini_and_log(
            prompt="Prompt 2",
            role="fast_extract",
            config_path=str(cfg_file),
            client=mock_client,
            created_at_utc="2026-12-18T00:00:02+00:00",
        )

        assert t1 == "primary-result"
        assert tel1.model == "gemini-3.5-flash-lite"
        assert tel1.total_tokens == 1200
        assert len(h1) == 64

        assert t2 == "fallback-result"
        assert tel2.model == "gemini-3.1-flash-lite-preview"
        assert tel2.total_tokens == 600
        assert len(h2) == 64

        rows = ledger.conn.execute(
            "SELECT payload_json FROM audit_ledger ORDER BY id ASC"
        ).fetchall()
        assert len(rows) == 2

        first_payload = json.loads(rows[0]["payload_json"])
        second_payload = json.loads(rows[1]["payload_json"])
        assert first_payload["telemetry"]["model"] == "gemini-3.5-flash-lite"
        assert first_payload["extra"]["role_requested"] == "fast_extract"
        assert second_payload["telemetry"]["model"] == "gemini-3.1-flash-lite-preview"
        assert second_payload["extra"]["role_requested"] == "fast_extract"

        chain_ok, reason = logger.verify_integrity()
        assert chain_ok is True
        assert reason is None


class TestBulkSyntheticTrades:
    def test_500_synthetic_trades_validate_and_chain(self) -> None:
        ledger = SqliteLedger(":memory:")
        logger = AuditLogger(ledger)

        message_types = ("MT541", "MT543", "FEE_FEED")
        currencies = ("USD", "GBP", "EUR", "JPY")
        isins = ("US0378331005", "GB00BH4HKS39", "NL0000235190", None)

        for i in range(1, 501):
            msg_type = message_types[i % len(message_types)]
            quantity = str(100 + (i * 7) % 5000)
            unit_price = f"{10 + (i * 13) % 450}.{(i * 37) % 100:02d}"
            fee_amount = "0.00" if msg_type != "FEE_FEED" else f"{(i % 25) + 1}.50"

            trade = TradeRecord(
                trade_id=f"SYN-{i:04d}",
                message_type=msg_type,
                currency=currencies[i % len(currencies)],
                isin=isins[i % len(isins)],
                quantity=quantity,
                unit_price=unit_price,
                fee_amount=fee_amount,
            )
            logger.log_event(
                "SYNTHETIC_TRADE_CHECK",
                trade=trade,
                created_at_utc=f"2026-12-18T00:{i // 60:02d}:{i % 60:02d}+00:00",
            )

        is_valid, reason = logger.verify_integrity()
        assert is_valid is True
        assert reason is None