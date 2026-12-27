from decimal import Decimal

from synthetic_work_economics.economics import format_currency


def test_currency_formatter_uses_two_places_for_aggregate_amounts():
    assert format_currency(Decimal("1234.567")) == "$1,234.57"
    assert format_currency(Decimal("0")) == "$0.00"


def test_small_nonzero_aggregate_amount_is_not_displayed_as_zero():
    assert format_currency(Decimal("0.0049")) == "$0.005"
    assert format_currency(Decimal("0.0000004")) == "$0.0000004"


def test_per_outcome_amount_uses_four_places_and_retains_more_when_needed():
    assert format_currency(Decimal("0.003"), precision=4) == "$0.0030"
    assert format_currency(Decimal("0.0000004"), precision=4) == "$0.0000004"


def test_unknown_invalid_and_currency_code_presentation_stay_distinct():
    assert format_currency(None) == "Unknown"
    assert format_currency("NaN") == "Unavailable"
    assert format_currency(Decimal("1.2"), "USD", include_currency_code=True) == "$1.20 USD"
    assert format_currency(Decimal("1.2"), "EUR") == "1.20 EUR"
