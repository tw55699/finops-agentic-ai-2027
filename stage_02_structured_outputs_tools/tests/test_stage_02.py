from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

from pydantic import ValidationError
import pytest

from data import init_ledger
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
from stage_02_structured_outputs_tools.schemas import (
    compute_trade_idempotency_key,
    parse_mt541_text,
    parse_swift_locale_decimal,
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
        "idempotency_key": trade.idempotency_key or "",
        "reconciliation_status": trade.reconciliation_status,
        "settlement_variance": str(trade.settlement_variance),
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
            "sender_reference": "CHK-0530-01",
            "settlement_timestamp": "2026-12-21T05:30:00+00:00",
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
        assert trade.expected_settlement_amount == Decimal("1002.25")
        assert trade.settlement_variance == Decimal("0.00")
        assert trade.reconciliation_status == "COMPUTED"
        assert isinstance(trade.idempotency_key, str) and len(trade.idempotency_key) == 64

    def test_settlement_amount_matching_supplied_value(self) -> None:
        trade = TradeRecord(
            trade_id="TRD-MATCH-01",
            message_type="MT541",
            currency="USD",
            quantity="50",
            unit_price="19.995",
            fee_amount="2.50",
            settlement_amount="1002.25",
        )
        assert trade.settlement_amount == Decimal("1002.25")
        assert trade.expected_settlement_amount == Decimal("1002.25")
        assert trade.settlement_variance == Decimal("0.00")
        assert trade.reconciliation_status == "MATCHED"

    def test_settlement_amount_mismatch_preserved_and_flagged(self) -> None:
        trade = TradeRecord(
            trade_id="TRD-MIS-01",
            message_type="MT541",
            currency="USD",
            quantity="50",
            unit_price="19.995",
            fee_amount="2.50",
            settlement_amount="1005.00",
        )
        assert trade.settlement_amount == Decimal("1005.00")
        assert trade.expected_settlement_amount == Decimal("1002.25")
        assert trade.settlement_variance == Decimal("2.75")
        assert trade.reconciliation_status == "SETTLEMENT_MISMATCH"

    def test_idempotency_key_independent_of_reconciliation_outcome(self) -> None:
        base_kwargs = {
            "trade_id": "TRD-IDEM-01",
            "message_type": "MT541",
            "currency": "USD",
            "isin": "US5949181045",
            "sender_reference": "TRD-IDEM-01",
            "quantity": Decimal("50"),
            "unit_price": Decimal("19.995"),
            "fee_amount": Decimal("2.50"),
            "settlement_amount": Decimal("1002.25"),
        }
        matched = TradeRecord(**base_kwargs)

        matched_key = compute_trade_idempotency_key(
            message_type=matched.message_type,
            currency=matched.currency,
            isin=matched.isin,
            sender_reference=matched.sender_reference or matched.trade_id,
            quantity=matched.quantity,
            unit_price=matched.unit_price,
            settlement_amount=matched.settlement_amount,  # type: ignore[arg-type]
            fee_amount=matched.fee_amount,
        )

        # Separately constructed mismatch view with no precomputed key must derive
        # the same key from its source fields.
        mismatched_view = TradeRecord.model_construct(
            **{
                **matched.model_dump(exclude={"idempotency_key"}),
                "idempotency_key": None,
                "expected_settlement_amount": Decimal("999.00"),
                "settlement_variance": Decimal("3.25"),
                "reconciliation_status": "SETTLEMENT_MISMATCH",
            }
        )
        view_key = compute_trade_idempotency_key(
            message_type=mismatched_view.message_type,
            currency=mismatched_view.currency,
            isin=mismatched_view.isin,
            sender_reference=mismatched_view.sender_reference or mismatched_view.trade_id,
            quantity=mismatched_view.quantity,
            unit_price=mismatched_view.unit_price,
            settlement_amount=mismatched_view.settlement_amount,  # type: ignore[arg-type]
            fee_amount=mismatched_view.fee_amount,
        )

        assert matched.reconciliation_status == "MATCHED"
        assert mismatched_view.reconciliation_status == "SETTLEMENT_MISMATCH"
        assert matched.idempotency_key == matched_key == view_key

    def test_idempotency_key_changes_when_source_settlement_changes(self) -> None:
        base_kwargs = {
            "trade_id": "TRD-IDEM-01",
            "message_type": "MT541",
            "currency": "USD",
            "quantity": "50",
            "unit_price": "19.995",
            "fee_amount": "2.50",
        }
        original = TradeRecord(**base_kwargs, settlement_amount="1002.25")
        revised = TradeRecord(**base_kwargs, settlement_amount="1005.00")

        assert original.reconciliation_status == "MATCHED"
        assert revised.reconciliation_status == "SETTLEMENT_MISMATCH"
        assert original.idempotency_key != revised.idempotency_key

    def test_idempotency_key_changes_when_unit_price_changes(self) -> None:
        base_kwargs = {
            "trade_id": "TRD-IDEM-01",
            "message_type": "MT541",
            "currency": "USD",
            "quantity": "50",
            "fee_amount": "2.50",
            "settlement_amount": "1002.25",
        }
        original = TradeRecord(**base_kwargs, unit_price="19.995")
        repriced = TradeRecord(**base_kwargs, unit_price="20.000")

        assert original.idempotency_key != repriced.idempotency_key

    def test_settlement_rounding_at_currency_precision_boundary(self) -> None:
        rounded_up = TradeRecord(
            trade_id="TRD-RND-UP",
            message_type="FEE_FEED",
            currency="USD",
            quantity="1",
            unit_price="1.005",
            fee_amount="0.00",
            settlement_amount="1.01",
        )
        assert rounded_up.reconciliation_status == "MATCHED"
        assert rounded_up.settlement_variance == Decimal("0.00")

        unrounded_mismatch = TradeRecord(
            trade_id="TRD-RND-MIS",
            message_type="FEE_FEED",
            currency="USD",
            quantity="1",
            unit_price="1.005",
            fee_amount="0.00",
            settlement_amount="1.00",
        )
        assert unrounded_mismatch.settlement_amount == Decimal("1.00")
        assert unrounded_mismatch.expected_settlement_amount == Decimal("1.01")
        assert unrounded_mismatch.settlement_variance == Decimal("-0.01")
        assert unrounded_mismatch.reconciliation_status == "SETTLEMENT_MISMATCH"

    def test_zero_and_negative_values_in_settlement_and_math(self) -> None:
        zero_fee = TradeRecord(
            trade_id="TRD-FEE-0",
            message_type="MT541",
            currency="USD",
            quantity="10",
            unit_price="25.00",
            fee_amount="0.00",
        )
        assert zero_fee.settlement_amount == Decimal("250.00")
        assert zero_fee.reconciliation_status == "COMPUTED"

        with pytest.raises(ValidationError):
            TradeRecord(
                trade_id="TRD-FEE-NEG",
                message_type="MT541",
                currency="USD",
                quantity="10",
                unit_price="25.00",
                fee_amount="-1.00",
            )

        neg_settlement = TradeRecord(
            trade_id="TRD-SET-NEG",
            message_type="MT541",
            currency="USD",
            quantity="10",
            unit_price="25.00",
            settlement_amount="-250.00",
        )
        assert neg_settlement.settlement_amount == Decimal("-250.00")
        assert neg_settlement.settlement_variance == Decimal("-500.00")
        assert neg_settlement.reconciliation_status == "SETTLEMENT_MISMATCH"

        with pytest.raises(ValidationError):
            TradeRecord(
                trade_id="TRD-QTY-0",
                message_type="MT541",
                currency="USD",
                quantity="0",
                unit_price="25.00",
            )

        assert compute_gross_settlement(Decimal("0"), Decimal("25.00"), Decimal("0.00")) == Decimal("0.00")
        assert convert_fx_exact(Decimal("0.00"), Decimal("1.25")) == Decimal("0.00")
        with pytest.raises(ValueError, match="fx_rate"):
            convert_fx_exact(Decimal("100.00"), Decimal("-1.00"))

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

    @pytest.mark.parametrize(
        "valid_ts",
        [
            "2026-12-21T05:30:00Z",
            "2026-12-21T05:30:00+00:00",
            "2026-12-21T13:30:00+08:00",
        ],
    )
    def test_settlement_timestamp_accepts_tz_aware_iso_8601(self, valid_ts: str) -> None:
        trade = TradeRecord(
            trade_id="TRD-TS-OK",
            message_type="MT541",
            currency="USD",
            settlement_timestamp=valid_ts,
            quantity="10",
            unit_price="100.00",
        )
        assert trade.settlement_timestamp == valid_ts

    @pytest.mark.parametrize(
        ("raw_ts", "expected_ts"),
        [
            ("  2026-12-21T05:30:00Z  ", "2026-12-21T05:30:00Z"),
            (" 2026-12-21T05:30:00z ", "2026-12-21T05:30:00z"),
        ],
    )
    def test_settlement_timestamp_strips_whitespace_and_preserves_z_case(
        self, raw_ts: str, expected_ts: str
    ) -> None:
        trade = TradeRecord(
            trade_id="TRD-TS-NORM",
            message_type="MT541",
            currency="USD",
            settlement_timestamp=raw_ts,
            quantity="10",
            unit_price="100.00",
        )
        assert trade.settlement_timestamp == expected_ts

    @pytest.mark.parametrize(
        "invalid_ts",
        [
            "2026-12-21T05:30:00",
            "2026-12-21",
            "not-a-timestamp",
        ],
    )
    def test_settlement_timestamp_rejects_naive_or_malformed_iso_8601(
        self, invalid_ts: str
    ) -> None:
        with pytest.raises(ValidationError):
            TradeRecord(
                trade_id="TRD-TS-BAD",
                message_type="MT541",
                currency="USD",
                settlement_timestamp=invalid_ts,
                quantity="10",
                unit_price="100.00",
            )

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("15000,00", Decimal("15000.00")),
            ("2,500.75", Decimal("2500.75")),
            ("124.875,25", Decimal("124875.25")),
            ("93,450.125", Decimal("93450.125")),
        ],
    )
    def test_parse_swift_locale_decimal(self, raw: str, expected: Decimal) -> None:
        assert parse_swift_locale_decimal(raw, field_name="amount") == expected

    def test_parse_swift_locale_decimal_ambiguous_three_digit_comma(self) -> None:
        # Ambiguous single comma + 3 digits: prefer US thousands grouping.
        assert parse_swift_locale_decimal("1,234", field_name="amount") == Decimal("1234")

    def test_parse_swift_locale_decimal_ambiguous_three_digit_dot(self) -> None:
        # Ambiguous single dot + 3 digits: prefer US decimal separator.
        assert parse_swift_locale_decimal("1.234", field_name="amount") == Decimal("1.234")

    def test_from_mt541_text_and_deterministic_idempotency_key(self) -> None:
        raw_mt541 = (
            ":16R:GENL\n:20C::SEME//TRD20270512A01\n:23G:NEWM\n:16S:GENL\n"
            ":16R:TRADDET\n:35B:ISIN US88160R1014\n:36B::SETT//UNIT/15000,00\n"
            ":19A::SETT//USD4200000,00\n:16S:TRADDET"
        )
        parsed = parse_mt541_text(raw_mt541)
        assert parsed["isin"] == "US88160R1014"
        assert parsed["currency"] == "USD"
        assert parsed["quantity"] == Decimal("15000.00")

        t1 = TradeRecord.from_mt541_text(
            raw_mt541,
            trade_id="MT541-001",
            settlement_timestamp="2026-12-21T05:30:00Z",
        )
        t2 = TradeRecord.from_mt541_text(
            raw_mt541,
            trade_id="MT541-001",
            settlement_timestamp="2026-12-21T05:30:00Z",
        )
        assert t1.idempotency_key == t2.idempotency_key
        assert t1.sender_reference == "TRD20270512A01"
        assert t1.settlement_amount == Decimal("4200000.00")
        assert t1.reconciliation_status == "MATCHED"

        ledger = SqliteLedger(":memory:")
        logger = AuditLogger(ledger)
        hash_1 = logger.log_event(
            "MT541_INGESTED",
            trade=t1,
            created_at_utc="2026-12-21T05:30:01+00:00",
        )
        hash_2 = logger.log_event(
            "MT541_REDELIVERED",
            trade=t2,
            created_at_utc="2026-12-21T05:30:02+00:00",
        )
        assert hash_1 != hash_2

        rows = ledger.conn.execute(
            "SELECT payload_json, entry_hash FROM audit_ledger ORDER BY id ASC"
        ).fetchall()
        assert len(rows) == 2
        payload_1 = json.loads(rows[0]["payload_json"])
        payload_2 = json.loads(rows[1]["payload_json"])
        assert payload_1["idempotency_key"] == t1.idempotency_key
        assert payload_2["idempotency_key"] == t2.idempotency_key
        assert rows[0]["entry_hash"] == hash_1
        assert rows[1]["entry_hash"] == hash_2

        chain_ok, chain_reason = logger.verify_integrity()
        assert chain_ok is True
        assert chain_reason is None

    def test_from_mt541_text_preserves_non_exact_division_and_flags_price_mismatch(self) -> None:
        non_exact_mt541 = (
            ":16R:GENL\n:20C::SEME//TRD-NONEXACT\n:16S:GENL\n"
            ":16R:TRADDET\n:35B:ISIN US88160R1014\n:36B::SETT//UNIT/3\n"
            ":19A::SETT//USD10.00\n:16S:TRADDET"
        )
        non_exact = TradeRecord.from_mt541_text(
            non_exact_mt541,
            trade_id="MT541-NONEXACT",
        )
        assert non_exact.settlement_amount == Decimal("10.00")
        assert non_exact.expected_settlement_amount == Decimal("10.00")
        assert non_exact.settlement_variance == Decimal("0.00")
        assert non_exact.reconciliation_status == "MATCHED"

        priced_mt541 = (
            ":16R:GENL\n:20C::SEME//TRD-PRICE-CHK\n:16S:GENL\n"
            ":16R:TRADDET\n:35B:ISIN US88160R1014\n:36B::SETT//UNIT/15000,00\n"
            ":19A::SETT//USD4200000,00\n:16S:TRADDET"
        )
        mismatch = TradeRecord.from_mt541_text(
            priced_mt541,
            trade_id="MT541-MISMATCH",
            unit_price="279.00",
        )
        assert mismatch.settlement_amount == Decimal("4200000.00")
        assert mismatch.expected_settlement_amount == Decimal("4185000.00")
        assert mismatch.settlement_variance == Decimal("15000.00")
        assert mismatch.reconciliation_status == "SETTLEMENT_MISMATCH"

    def test_from_mt541_text_rejects_missing_required_tags(self) -> None:
        incomplete_mt541 = ":16R:GENL\n:20C::SEME//BAD-01\n:35B:ISIN US88160R1014\n"
        with pytest.raises(ValueError, match="missing required"):
            TradeRecord.from_mt541_text(incomplete_mt541, trade_id="MT541-BAD")

    def test_llm_telemetry_totals_and_cost(self) -> None:
        telemetry = LlmTelemetry(
            provider="gemini",
            model="gemini-3.5-flash-lite",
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
            sender_reference="TRD-100",
            settlement_timestamp="2026-12-17T14:00:00+00:00",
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

        rows = ledger.conn.execute(
            "SELECT payload_json FROM audit_ledger ORDER BY id ASC"
        ).fetchall()
        first_payload = json.loads(rows[0]["payload_json"])
        assert first_payload["idempotency_key"] == trade.idempotency_key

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

    def test_seed_morning_crisis_ledger_end_to_end(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(init_ledger, "DATA_DIR", tmp_path)
        db_file = tmp_path / "finops.db"
        ok, reason = init_ledger.seed_morning_crisis_ledger(db_file)
        assert ok is True
        assert reason is None

        conn = sqlite3.connect(db_file)
        conn.row_factory = sqlite3.Row
        try:
            pos_row = conn.execute(
                "SELECT idempotency_key FROM positions_and_cash WHERE account_id = 'PB-PRIME-01'"
            ).fetchone()
            audit_row = conn.execute(
                "SELECT payload_json FROM audit_ledger WHERE event_type = 'UNRECORDED_SETTLEMENT_PAYOUT'"
            ).fetchone()
        finally:
            conn.close()

        assert pos_row is not None
        assert audit_row is not None
        payload = json.loads(audit_row["payload_json"])
        assert pos_row["idempotency_key"] == payload["idempotency_key"]
        assert payload["trade"]["idempotency_key"] == pos_row["idempotency_key"]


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


class TestTelemetryPricingTraceability:
    def test_preserves_distinct_input_and_output_rates_and_cost_sum(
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
roles:
  fast_extract:
    primary_model: gemini-3.5-flash-lite
    fallbacks: []
""",
            encoding="utf-8",
        )

        resp = SimpleNamespace(
            text="ok",
            usage_metadata=SimpleNamespace(
                prompt_token_count=100_000,
                candidates_token_count=40_000,
            ),
        )
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = resp

        ledger = SqliteLedger(":memory:")
        logger = AuditLogger(ledger)

        _, telemetry, _ = logger.call_gemini_and_log(
            prompt="Check rates",
            role="fast_extract",
            config_path=str(cfg_file),
            client=mock_client,
            created_at_utc="2026-12-22T01:53:00+00:00",
        )

        expected_input_cost = Decimal("0.030000")
        expected_output_cost = Decimal("0.100000")
        expected_total = (expected_input_cost + expected_output_cost).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )

        assert telemetry.input_cost_per_1m_usd == Decimal("0.30")
        assert telemetry.output_cost_per_1m_usd == Decimal("2.50")
        assert telemetry.input_cost_per_1m_usd != telemetry.output_cost_per_1m_usd
        assert telemetry.estimated_cost_usd == expected_total

        row = ledger.conn.execute(
            "SELECT payload_json FROM audit_ledger ORDER BY id DESC LIMIT 1"
        ).fetchone()
        payload = json.loads(row["payload_json"])

        assert Decimal(payload["telemetry"]["input_cost_per_1m_usd"]) == Decimal("0.30")
        assert Decimal(payload["telemetry"]["output_cost_per_1m_usd"]) == Decimal("2.50")
        assert payload["extra"]["input_cost_usd"] == str(expected_input_cost)
        assert payload["extra"]["output_cost_usd"] == str(expected_output_cost)
        assert (
            Decimal(payload["extra"]["input_cost_usd"])
            + Decimal(payload["extra"]["output_cost_usd"])
            == Decimal(payload["telemetry"]["estimated_cost_usd"])
        )

    def test_fallback_model_uses_fallback_pricing_rates_not_primary(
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
  primary-model:
    input: 1.50
    output: 7.50
  fallback-model:
    input: 0.25
    output: 1.50
roles:
  fast_extract:
    primary_model: primary-model
    fallbacks:
      - fallback-model
""",
            encoding="utf-8",
        )

        fallback_resp = SimpleNamespace(
            text="fallback-ok",
            usage_metadata=SimpleNamespace(
                prompt_token_count=200_000,
                candidates_token_count=50_000,
            ),
        )

        def side_effect(model: str, contents: str, config: object):
            if model == "primary-model":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return fallback_resp

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = side_effect

        ledger = SqliteLedger(":memory:")
        logger = AuditLogger(ledger)

        text, telemetry, _ = logger.call_gemini_and_log(
            prompt="Fallback rate check",
            role="fast_extract",
            config_path=str(cfg_file),
            client=mock_client,
            created_at_utc="2026-12-22T03:05:00+00:00",
        )

        assert text == "fallback-ok"
        assert telemetry.model == "fallback-model"
        assert telemetry.input_cost_per_1m_usd == Decimal("0.25")
        assert telemetry.output_cost_per_1m_usd == Decimal("1.50")
        assert telemetry.estimated_cost_usd == Decimal("0.125000")

        row = ledger.conn.execute(
            "SELECT payload_json FROM audit_ledger ORDER BY id DESC LIMIT 1"
        ).fetchone()
        payload = json.loads(row["payload_json"])
        assert payload["telemetry"]["model"] == "fallback-model"
        assert payload["extra"]["pricing_source"] == "config_pricing_usd_per_1m_tokens"
        assert Decimal(payload["telemetry"]["input_cost_per_1m_usd"]) == Decimal("0.25")
        assert Decimal(payload["telemetry"]["output_cost_per_1m_usd"]) == Decimal("1.50")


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