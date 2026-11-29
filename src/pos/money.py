"""Strict integer-satang monetary helpers (rejects binary float)."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def baht_to_satang(amount: str | int | Decimal) -> int:
    if isinstance(amount, float) or isinstance(amount, bool):
        raise TypeError("Binary float is forbidden for monetary values; pass str, int, or Decimal.")
    try:
        dec = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid monetary amount: {amount!r}") from exc
    satang = int(dec * 100)
    if satang < 0:
        raise ValueError("Monetary amount cannot be negative.")
    return satang


def format_baht(satang: int) -> str:
    if not isinstance(satang, int) or isinstance(satang, bool):
        raise TypeError("Satang must be an integer.")
    sign = "-" if satang < 0 else ""
    abs_val = abs(satang)
    baht, rem = divmod(abs_val, 100)
    return f"{sign}{baht:,}.{rem:02d}"
