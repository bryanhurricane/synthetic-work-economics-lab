"""Display-only formatting for monetary measurements and scenarios."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Any


def format_currency(
    value: Any,
    currency: str | None = "USD",
    *,
    precision: int = 2,
    include_currency_code: bool = False,
) -> str:
    """Format an amount without changing its source value or calculation precision.

    Aggregate amounts default to cents; callers can request four places for a
    per-outcome amount. If rounding at that precision would hide a nonzero
    amount as zero, precision increases only enough to keep it visibly nonzero.
    ``None`` remains Unknown and an explicit Decimal zero remains zero.
    """
    if value is None:
        return "Unknown"
    if isinstance(precision, bool) or not isinstance(precision, int) or precision < 0:
        raise ValueError("precision must be a non-negative integer")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return "Unavailable"
    if not amount.is_finite():
        return "Unavailable"

    places = precision
    needed_precision = max(28, len(amount.as_tuple().digits) + max(places, amount.adjusted() + 1, -amount.adjusted() if amount else 0) + 2)
    with localcontext() as context:
        context.prec = needed_precision
        quantum = Decimal(1).scaleb(-places)
        rounded = amount.quantize(quantum, rounding=ROUND_HALF_UP)
        while amount != 0 and rounded == 0:
            places += 1
            quantum = Decimal(1).scaleb(-places)
            rounded = amount.quantize(quantum, rounding=ROUND_HALF_UP)

    rendered = f"{rounded:,.{places}f}"
    if currency == "USD":
        rendered = f"${rendered}"
    elif currency:
        rendered = f"{rendered} {currency}"
    else:
        rendered = f"{rendered} Currency unavailable"
    if include_currency_code and currency == "USD":
        rendered += " USD"
    return rendered
