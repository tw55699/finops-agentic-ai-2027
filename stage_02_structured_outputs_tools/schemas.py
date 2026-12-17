from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .decimal_calculator import compute_gross_settlement, parse_exact_decimal


class TradeRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    trade_id: str = Field(min_length=1, max_length=64)
    message_type: Literal["MT541", "MT543", "FEE_FEED"]
    currency: str = Field(min_length=3, max_length=3)
    isin: str | None = Field(default=None, min_length=12, max_length=12)
    quantity: Decimal
    unit_price: Decimal
    fee_amount: Decimal = Field(default=Decimal("0.00"))
    settlement_amount: Decimal | None = Field(default=None)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        upper = v.upper()
        if not upper.isalpha():
            raise ValueError("currency must be a 3-letter ISO alphabetic code")
        return upper

    @field_validator(
        "quantity", "unit_price", "fee_amount", "settlement_amount", mode="before"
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
    def populate_or_verify_settlement(self) -> TradeRecord:
        expected_net = compute_gross_settlement(
            self.quantity, self.unit_price, self.fee_amount
        )
        if self.settlement_amount is None:
            self.settlement_amount = expected_net
        return self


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