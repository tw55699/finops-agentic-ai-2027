from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .decimal_calculator import compute_gross_settlement, parse_exact_decimal

ISO_8601_TZ_HINT = (
    "ISO 8601 timestamp must include a timezone offset (e.g. 'Z' or '+00:00')"
)

TAG_LINE_RE = re.compile(r"^:([0-9]{2}[A-Z]):(.*)$")
ISIN_RE = re.compile(r"\bISIN\s+([A-Z0-9]{12})\b")
QTY_19A_RE = re.compile(r"^(?::?[^A-Z]*)?([A-Z]{3})\s*([0-9][0-9.,]*)$")
QTY_36B_RE = re.compile(r"^(?::?[^/]+//(?:UNIT|FAMT)/)([0-9][0-9.,]*)$")


def compute_trade_idempotency_key(
    *,
    message_type: str,
    currency: str,
    isin: str | None,
    sender_reference: str,
    quantity: Decimal,
    unit_price: Decimal,
    settlement_amount: Decimal,
    fee_amount: Decimal,
) -> str:
    """Compute deterministic SHA-256 idempotency key from immutable business fields."""
    canonical = {
        "message_type": message_type,
        "currency": currency,
        "isin": isin,
        "sender_reference": sender_reference,
        "quantity": str(quantity),
        "unit_price": str(unit_price),
        "settlement_amount": str(settlement_amount),
        "fee_amount": str(fee_amount),
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def parse_swift_locale_decimal(raw: str, *, field_name: str) -> Decimal:
    """Convert SWIFT/locale numeric strings (e.g. '124.875,25' or '93,450.125') to Decimal."""
    cleaned = raw.strip().replace(" ", "")
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty")

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            # European style: 124.875,25 -> 124875.25
            normalized = cleaned.replace(".", "").replace(",", ".")
        else:
            # US style: 93,450.125 -> 93450.125
            normalized = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) == 3:
            # Ambiguous single comma + 3 digits: prefer US thousands grouping.
            normalized = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) in (1, 2):
            # Decimal comma.
            normalized = f"{parts[0]}.{parts[1]}"
        else:
            normalized = cleaned.replace(",", "")
    else:
        normalized = cleaned

    try:
        value = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid SWIFT decimal for {field_name}: {raw!r}") from exc

    if not value.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return value


def parse_mt541_text(raw_text: str) -> dict[str, object]:
    """Extract core ISO 15022 MT541 fields from raw SWIFT message text."""
    tags: dict[str, list[str]] = {}
    for line in raw_text.splitlines():
        stripped = line.strip()
        match = TAG_LINE_RE.match(stripped)
        if match:
            tag_code, tag_body = match.group(1), match.group(2).strip()
            tags.setdefault(tag_code, []).append(tag_body)

    sender_ref = None
    for ref in tags.get("20C", []):
        if ref.startswith(":SEME//"):
            sender_ref = ref.removeprefix(":SEME//").strip()
            break

    isin = None
    for body in tags.get("35B", []):
        isin_match = ISIN_RE.search(body.upper())
        if isin_match:
            isin = isin_match.group(1)
            break

    quantity: Decimal | None = None
    for body in tags.get("36B", []):
        qty_match = QTY_36B_RE.match(body.upper().replace(" ", ""))
        if qty_match:
            quantity = parse_swift_locale_decimal(qty_match.group(1), field_name="quantity")
            break

    currency: str | None = None
    settlement_amount: Decimal | None = None
    for body in tags.get("19A", []):
        amt_match = QTY_19A_RE.match(body.upper().replace(":SETT//", ""))
        if amt_match:
            currency = amt_match.group(1)
            settlement_amount = parse_swift_locale_decimal(
                amt_match.group(2), field_name="settlement_amount"
            )
            break

    unit_price: Decimal | None = None
    if quantity and settlement_amount and quantity > Decimal("0"):
        unit_price = (settlement_amount / quantity).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )

    return {
        "message_type": "MT541",
        "sender_reference": sender_ref,
        "isin": isin,
        "currency": currency,
        "quantity": quantity,
        "settlement_amount": settlement_amount,
        "unit_price": unit_price,
        "raw_tags": tags,
    }


class TradeRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    trade_id: str = Field(min_length=1, max_length=64)
    message_type: Literal["MT541", "MT543", "FEE_FEED"]
    currency: str = Field(min_length=3, max_length=3)
    isin: str | None = Field(default=None, min_length=12, max_length=12)
    sender_reference: str | None = Field(default=None, max_length=64)
    settlement_timestamp: str | None = Field(default=None)
    raw_swift_message: str | None = Field(default=None)
    quantity: Decimal
    unit_price: Decimal
    fee_amount: Decimal = Field(default=Decimal("0.00"))
    settlement_amount: Decimal | None = Field(default=None)
    expected_settlement_amount: Decimal | None = Field(default=None)
    settlement_variance: Decimal | None = Field(default=None)
    reconciliation_status: Literal[
        "COMPUTED", "MATCHED", "SETTLEMENT_MISMATCH"
    ] = "COMPUTED"
    idempotency_key: str | None = Field(default=None)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        upper = v.upper()
        if not upper.isalpha():
            raise ValueError("currency must be a 3-letter ISO alphabetic code")
        return upper

    @field_validator("settlement_timestamp")
    @classmethod
    def validate_iso_8601_timestamp(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        iso_candidate = (
            cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
        )
        try:
            parsed = datetime.fromisoformat(iso_candidate)
        except ValueError as exc:
            raise ValueError(f"Invalid ISO 8601 timestamp: {v!r}") from exc
        if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
            raise ValueError(ISO_8601_TZ_HINT)
        return cleaned

    @field_validator(
        "quantity",
        "unit_price",
        "fee_amount",
        "settlement_amount",
        "expected_settlement_amount",
        "settlement_variance",
        mode="before",
    )
    @classmethod
    def validate_decimals_before(cls, v: object, info) -> object:
        if v is None:
            return None
        return parse_exact_decimal(v, field_name=info.field_name)

    @field_validator("quantity", "unit_price")
    @classmethod
    def validate_positive(cls, v: Decimal, info) -> Decimal:
        if v <= Decimal("0"):
            raise ValueError(f"{info.field_name} must be greater than 0")
        return v

    @field_validator("fee_amount")
    @classmethod
    def validate_non_negative_fee(cls, v: Decimal) -> Decimal:
        if v < Decimal("0"):
            raise ValueError("fee_amount cannot be negative")
        return v

    @model_validator(mode="after")
    def populate_settlement_and_idempotency(self) -> TradeRecord:
        expected_net = compute_gross_settlement(
            self.quantity, self.unit_price, self.fee_amount
        )
        self.expected_settlement_amount = expected_net

        if self.settlement_amount is None:
            self.settlement_amount = expected_net
            self.settlement_variance = Decimal("0.00")
            self.reconciliation_status = "COMPUTED"
        elif self.settlement_amount == expected_net:
            self.settlement_variance = Decimal("0.00")
            self.reconciliation_status = "MATCHED"
        else:
            self.settlement_variance = self.settlement_amount - expected_net
            self.reconciliation_status = "SETTLEMENT_MISMATCH"

        if not self.idempotency_key:
            self.idempotency_key = compute_trade_idempotency_key(
                message_type=self.message_type,
                currency=self.currency,
                isin=self.isin,
                sender_reference=self.sender_reference or self.trade_id,
                quantity=self.quantity,
                unit_price=self.unit_price,
                settlement_amount=self.settlement_amount,
                fee_amount=self.fee_amount,
            )
        return self

    @classmethod
    def from_mt541_text(
        cls,
        raw_text: str,
        *,
        trade_id: str,
        settlement_timestamp: str | None = None,
        fee_amount: Decimal | str = Decimal("0.00"),
        unit_price: Decimal | str | None = None,
    ) -> TradeRecord:
        """Build a TradeRecord from MT541 text while preserving :19A: settlement.

        Note: When `unit_price` is omitted, it is inferred from `:19A: / :36B:`
        assuming `fee_amount == 0`; supply an explicit `unit_price` for
        independent price or fee-adjusted reconciliation.
        """
        parsed = parse_mt541_text(raw_text)
        parsed_qty = parsed["quantity"]
        parsed_settlement = parsed["settlement_amount"]
        resolved_price = unit_price if unit_price is not None else parsed["unit_price"]

        if parsed["currency"] is None or parsed_qty is None or resolved_price is None:
            raise ValueError("MT541 payload missing required :19A: or :36B: fields")

        return cls(
            trade_id=trade_id,
            message_type="MT541",
            currency=str(parsed["currency"]),
            isin=parsed["isin"],  # type: ignore[arg-type]
            sender_reference=parsed["sender_reference"],  # type: ignore[arg-type]
            settlement_timestamp=settlement_timestamp,
            raw_swift_message=raw_text,
            quantity=parsed_qty,  # type: ignore[arg-type]
            unit_price=resolved_price,  # type: ignore[arg-type]
            fee_amount=fee_amount,
            settlement_amount=parsed_settlement,  # type: ignore[arg-type]
        )


class LlmTelemetry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    input_cost_per_1m_usd: Decimal = Field(ge=Decimal("0"))
    output_cost_per_1m_usd: Decimal = Field(ge=Decimal("0"))
    latency_ms: Decimal = Field(ge=Decimal("0"))

    @field_validator(
        "input_cost_per_1m_usd", "output_cost_per_1m_usd", "latency_ms", mode="before"
    )
    @classmethod
    def parse_telemetry_decimals(cls, v: object, info) -> object:
        return parse_exact_decimal(v, field_name=info.field_name)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def estimated_cost_usd(self) -> Decimal:
        million = Decimal("1000000")
        input_cost = (Decimal(self.prompt_tokens) * self.input_cost_per_1m_usd) / million
        output_cost = (
            Decimal(self.completion_tokens) * self.output_cost_per_1m_usd
        ) / million
        return (input_cost + output_cost).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )