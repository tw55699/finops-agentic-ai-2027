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
        trap_notes="Comma decimals on quantity and amount without space after currency.",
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
        trap_notes="Mixed separators: comma thousands + dot decimal vs. dot thousands + comma decimal.",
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
        trap_notes="Three decimal places, space after currency code, and integer quantity.",
    ),
    TradeSnippet(
        trade_id="FEE-002",
        message_type="FEE_FEED",
        raw_text=(
            "CUSTODIAN FEE :: REF 99401-02 :: ACCT FRA-OPS-02 :: "
            "QTY 4.250 :: FEE 318,90 €"
        ),
        expected_quantity=Decimal("4.250"),
        expected_amount=Decimal("318.90"),
        expected_currency="EUR",
        expected_isin=None,
        trap_notes="Three-decimal quantity (4.250), comma decimal + trailing symbol (318,90 €), and null ISIN.",
    ),
]


def get_fixtures(message_type: MessageKind | None = None) -> list[TradeSnippet]:
    """Return all trade/fee fixtures or filter by message type."""
    if message_type is None:
        return list(MT541_AND_FEE_FIXTURES)
    return [item for item in MT541_AND_FEE_FIXTURES if item.message_type == message_type]