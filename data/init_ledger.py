from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from stage_02_structured_outputs_tools import (
    AuditLogger,
    LlmTelemetry,
    SqliteLedger,
    TradeRecord,
    compute_bps_delta,
    compute_gross_settlement,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
DB_PATH = DATA_DIR / "finops_ledger.db"

MT541_SAMPLE = (
    ":16R:GENL\n:20C::SEME//SETT-0530-01\n:23G:NEWM\n:16S:GENL\n"
    ":16R:TRADDET\n:35B:ISIN US88160R1014\n:36B::SETT//UNIT/15000,00\n"
    ":19A::SETT//USD4200000,00\n:16S:TRADDET"
)


def ensure_data_layout() -> None:
    (DATA_DIR / "raw_custodian_feeds").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "sample_mandates").mkdir(parents=True, exist_ok=True)


def seed_morning_crisis_ledger(db_path: Path = DB_PATH) -> tuple[bool, str | None]:
    ensure_data_layout()
    if db_path.exists():
        db_path.unlink()

    ledger = SqliteLedger(db_path)
    logger = AuditLogger(ledger)

    payout = TradeRecord(
        trade_id="SETT-0530-01",
        message_type="MT541",
        currency="USD",
        isin="US88160R1014",
        sender_reference="SETT-0530-01",
        settlement_timestamp="2026-12-17T05:30:05+00:00",
        raw_swift_message=MT541_SAMPLE,
        quantity="15000",
        unit_price="280.00",
        fee_amount="0.00",
    )
    borrow_fee = TradeRecord(
        trade_id="FEE-0530-01",
        message_type="FEE_FEED",
        currency="USD",
        isin="US88160R1014",
        sender_reference="FEE-0530-01",
        settlement_timestamp="2026-12-17T05:30:10+00:00",
        quantity="1",
        unit_price="4200000.00",
        fee_amount="0.00",
    )

    with ledger.conn:
        ledger.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS positions_and_cash (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                asset_key TEXT NOT NULL,
                currency TEXT NOT NULL,
                expected_qty TEXT NOT NULL,
                observed_qty TEXT NOT NULL,
                expected_cash TEXT NOT NULL,
                observed_cash TEXT NOT NULL,
                break_reason TEXT NOT NULL,
                idempotency_key TEXT
            )
            """
        )
        ledger.conn.execute(
            """
            INSERT INTO positions_and_cash (
                account_id, asset_key, currency,
                expected_qty, observed_qty,
                expected_cash, observed_cash, break_reason, idempotency_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "PB-PRIME-01",
                "US88160R1014",
                "USD",
                "15000",
                "0",
                "4200000.00",
                "0.00",
                "Unrecorded settlement payout + prime broker borrowing fee anomaly",
                payout.idempotency_key,
            ),
        )

    telemetry = LlmTelemetry(
        provider="gemini",
        model="gemini-3.5-flash-lite",
        prompt_tokens=410,
        completion_tokens=92,
        input_cost_per_1m_usd="0.30",
        output_cost_per_1m_usd="2.50",
        latency_ms="110.4",
    )

    net_payout = compute_gross_settlement(
        payout.quantity, payout.unit_price, payout.fee_amount
    )
    bps_impact = compute_bps_delta(Decimal("4200000.00"), Decimal("4195800.00"))

    try:
        logged_db_path = str(db_path.resolve().relative_to(REPO_ROOT.resolve()))
    except ValueError:
        logged_db_path = str(db_path)

    logger.log_event(
        "MORNING_INGEST_STARTED",
        extra={
            "session": "05:30_AM_LIQUIDITY_CHECK",
            "db_path": logged_db_path,
        },
        created_at_utc="2026-12-17T05:30:00+00:00",
    )
    logger.log_event(
        "UNRECORDED_SETTLEMENT_PAYOUT",
        trade=payout,
        extra={
            "net_payout_usd": str(net_payout),
            "unaccounted_shares": "15000",
            "idempotency_key": payout.idempotency_key or "",
        },
        created_at_utc="2026-12-17T05:30:05+00:00",
    )
    logger.log_event(
        "ANOMALOUS_BORROW_FEE_DETECTED",
        trade=borrow_fee,
        telemetry=telemetry,
        extra={
            "cash_deficit_usd": "4200000.00",
            "bps_delta_vs_baseline": str(bps_impact),
            "idempotency_key": borrow_fee.idempotency_key or "",
        },
        created_at_utc="2026-12-17T05:30:10+00:00",
    )

    return logger.verify_integrity()


if __name__ == "__main__":
    ok, reason = seed_morning_crisis_ledger()
    print(f"Seeded {DB_PATH} -> integrity={ok}, reason={reason}")