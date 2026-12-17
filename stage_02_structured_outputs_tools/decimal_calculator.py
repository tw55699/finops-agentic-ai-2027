from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def parse_exact_decimal(value: object, *, field_name: str = "value") -> Decimal:
    """Convert string, int, or Decimal into a finite Decimal without using float."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean")
    if isinstance(value, float):
        raise ValueError(f"{field_name} cannot be a float; pass str, int, or Decimal")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(f"{field_name} cannot be empty")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"{field_name} is not a valid Decimal: {value!r}") from exc
    else:
        raise ValueError(f"Unsupported type for {field_name}: {type(value).__name__}")

    if not dec.is_finite():
        raise ValueError(f"{field_name} must be a finite Decimal")
    return dec


def quantize_money(amount: Decimal, *, scale: str = "0.01") -> Decimal:
    """Quantize a monetary Decimal explicitly using ROUND_HALF_UP."""
    return amount.quantize(Decimal(scale), rounding=ROUND_HALF_UP)


def compute_gross_settlement(
    quantity: Decimal,
    unit_price: Decimal,
    fee_amount: Decimal = Decimal("0.00"),
    *,
    money_scale: str = "0.01",
) -> Decimal:
    """Compute net cash movement from exact Decimals: (quantity * price) + fee."""
    gross = quantity * unit_price
    net = gross + fee_amount
    return quantize_money(net, scale=money_scale)


def convert_fx_exact(
    amount: Decimal,
    fx_rate: Decimal,
    *,
    money_scale: str = "0.01",
) -> Decimal:
    """Convert an amount using an exact Decimal FX rate and explicit rounding."""
    if fx_rate <= Decimal("0"):
        raise ValueError("fx_rate must be strictly positive")
    converted = amount * fx_rate
    return quantize_money(converted, scale=money_scale)


def compute_bps_delta(actual: Decimal, expected: Decimal) -> Decimal:
    """Compute basis-point variance: ((actual - expected) / expected) * 10000."""
    if expected == Decimal("0"):
        raise ValueError("expected cannot be zero when computing basis points")
    delta_ratio = (actual - expected) / expected
    return (delta_ratio * Decimal("10000")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )