from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

MessageKind = Literal["MT541", "FEE_FEED"]


@dataclass(frozen=True)
class TradeSnippet:
    trade_id: str
    message_type: MessageKind
    raw_text: str
    expected_quantity: Decimal | None
    expected_amount: Decimal | None
    expected_currency: str
    expected_isin: str | None
    trap_notes: str


MT541_AND_FEE_FIXTURES: list[TradeSnippet] = [
    TradeSnippet(
        trade_id="MT541-001",
        message_type="MT541",
        raw_text=(
            ":16R:GENL\n:20C::SEME//TRD20270512A01\n:23G:NEWM\n:16S:GENL\n"
            ":16R:TRADDET\n:35B:ISIN US88160R1014\n:36B::SETT//UNIT/15000,00\n"
            ":19A::SETT//USD4200000,00\n:16S:TRADDET"
        ),
        expected_quantity=Decimal("15000.00"),
        expected_amount=Decimal("4200000.00"),
        expected_currency="USD",
        expected_isin="US88160R1014",
        trap_notes="Comma decimals on both quantity (15000,00) and settlement amount (4200000,00).",
    ),
    TradeSnippet(
        trade_id="MT541-002",
        message_type="MT541",
        raw_text=(
            ":20C::SEME//GBP-RECV-882\n:35B:ISIN GB0002634946\n"
            ":36B::SETT//UNIT/1250,00\n:19A::SETT//GBP18750,50"
        ),
        expected_quantity=Decimal("1250.00"),
        expected_amount=Decimal("18750.50"),
        expected_currency="GBP",
        expected_isin="GB0002634946",
        trap_notes="Classic comma decimal 1250,00 in quantity alongside period decimal 18750.50 in settlement.",
    ),
    TradeSnippet(
        trade_id="MT541-003",
        message_type="MT541",
        raw_text=(
            ":20C::SEME//EUR-SWAP-19\n:35B:ISIN DE0007164600\n"
            ":36B::SETT//UNIT/2,500.75\n:19A::SETT//EUR124.875,25"
        ),
        expected_quantity=Decimal("2500.75"),
        expected_amount=Decimal("124875.25"),
        expected_currency="EUR",
        expected_isin="DE0007164600",
        trap_notes="Period thousand separator + decimal in quantity vs. comma-separated clusters in EUR amount.",
    ),
    TradeSnippet(
        trade_id="MT541-004",
        message_type="MT541",
        raw_text=(
            ":20C::SEME//BROKER-CORRUPT-04\n:35B:ISIN US0378331005\n"
            ":36B::SETT//UNIT/600\n:19A::SETT//USD 93,450.125"
        ),
        expected_quantity=Decimal("600"),
        expected_amount=Decimal("93450.125"),
        expected_currency="USD",
        expected_isin="US0378331005",
        trap_notes="Three decimal places (125) and space after currency code; watch out for rounding to 2 decimals.",
    ),
    TradeSnippet(
        trade_id="FEE-001",
        message_type="FEE_FEED",
        raw_text=(
            "CUSTODIAN BORROW FEE | ACCT: PRIME-LDN-09 | ISIN: US5949181045 | "
            "SHARES: 10,000 | FEE: £1.250,00 (VAT INCL)"
        ),
        expected_quantity=Decimal("10000"),
        expected_amount=Decimal("1250.00"),
        expected_currency="GBP",
        expected_isin="US5949181045",
    trap_notes="Period thousands separator + comma decimal on fee (£1.250,00); tests decimal parsing without inflating scale.",
    ),
    TradeSnippet(
        trade_id="FEE-002",
        message_type="FEE_FEED",
        raw_text=(
            "SETTLEMENT PENALTY ADVICE :: REF 99401 :: CCY EUR :: "
            "QTY 4.250 :: CHARGE €318,90"
        ),
        expected_quantity=Decimal("4250"),
        expected_amount=Decimal("318.90"),
        expected_currency="EUR",
        expected_isin=None,
        trap_notes="Dot in 4.250 acts as thousands separator in EU format while comma in 318,90 is decimal.",
    ),
    TradeSnippet(
            trade_id="FEE-003",
            message_type="FEE_FEED",
            raw_text=(
                "CUSTODIAN RECON FEE :: REF 99402 :: ACCT FRA-OPS-02 :: "
                "SHARES 500 :: AMOUNT 318,90 €"
            ),
            expected_quantity=Decimal("500"),
            expected_amount=Decimal("318.90"),
            expected_currency="EUR",
            expected_isin=None,
            trap_notes="Trailing euro symbol after comma decimal (318,90 €); tests right-side currency placement with EU decimal.",
        ),
]


def get_fixtures(message_type: MessageKind | None = None) -> list[TradeSnippet]:
    """Return all trade/fee fixtures or filter by message type."""
    if message_type is None:
        return list(MT541_AND_FEE_FIXTURES)
    return [item for item in MT541_AND_FEE_FIXTURES if item.message_type == message_type]