"""Focused pricing tests for app.core.ancillaries that close mutation-testing gaps.

They pin multi-seat totals, the default seat count, cent rounding and the
float type of every money field. Catalog overrides are synthetic and are
restored by monkeypatch after each test.
"""

import pytest

from app.core import ancillaries
from app.core.ancillaries import calculate_ancillary_breakdown

MONEY_FIELDS = ("baggage", "seat", "meal")


def _assert_money_is_float(total, breakdown):
    assert isinstance(total, float)
    assert isinstance(breakdown["per_passenger_ancillary"], float)
    assert isinstance(breakdown["total_ancillary"], float)
    for item in MONEY_FIELDS:
        assert isinstance(breakdown[item]["total"], float)


def test_default_is_one_seat():
    total, breakdown = calculate_ancillary_breakdown(1, "WINDOW_AISLE", "GOURMET")
    assert breakdown["seats_count"] == 1
    assert total == 70.0
    assert breakdown["baggage"]["total"] == 35.0


def test_multi_seat_totals_multiply_each_line_item():
    total, breakdown = calculate_ancillary_breakdown(2, "EXTRA_LEGROOM", "GOURMET", seats=3)
    assert breakdown["baggage"] == {
        "tier": 2,
        "name": "2 Checked Bags (46kg total)",
        "unit_price": 70.0,
        "total": 210.0,
    }
    assert breakdown["seat"] == {
        "tier": "EXTRA_LEGROOM",
        "name": "Extra Legroom (Exit Row)",
        "unit_price": 45.0,
        "total": 135.0,
    }
    assert breakdown["meal"] == {
        "tier": "GOURMET",
        "name": "Chef Gourmet Meal & Beverage",
        "unit_price": 20.0,
        "total": 60.0,
    }
    assert breakdown["per_passenger_ancillary"] == 135.0
    assert total == breakdown["total_ancillary"] == 405.0
    _assert_money_is_float(total, breakdown)


def test_money_fields_stay_float_for_whole_amounts():
    total, breakdown = calculate_ancillary_breakdown(1, "WINDOW_AISLE", "GOURMET", seats=2)
    _assert_money_is_float(total, breakdown)


def test_amounts_are_rounded_to_cents(monkeypatch):
    monkeypatch.setitem(
        ancillaries.BAGGAGE_OPTIONS, 9, {"id": 9, "name": "Synthetic Bag", "price": 10.333, "unit": "per passenger"}
    )
    monkeypatch.setitem(ancillaries.SEAT_OPTIONS, "SYNTH", {"id": "SYNTH", "name": "Synthetic Seat", "price": 5.111})
    monkeypatch.setitem(ancillaries.MEAL_OPTIONS, "SYNTH", {"id": "SYNTH", "name": "Synthetic Meal", "price": 2.222})

    total, breakdown = calculate_ancillary_breakdown(9, "SYNTH", "SYNTH", seats=3)

    assert breakdown["baggage"]["total"] == 31.0  # 30.999 -> 31.00
    assert breakdown["seat"]["total"] == 15.33  # 15.333 -> 15.33
    assert breakdown["meal"]["total"] == 6.67  # 6.666 -> 6.67
    assert breakdown["per_passenger_ancillary"] == 17.67  # 17.666 -> 17.67
    assert total == breakdown["total_ancillary"] == 53.01  # 17.67 * 3
    _assert_money_is_float(total, breakdown)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ((7, "STANDARD", "STANDARD"), "Invalid baggage tier: 7"),
        ((0, "FIRST_CLASS", "STANDARD"), "Invalid seat preference: FIRST_CLASS"),
        ((0, "STANDARD", "CAVIAR"), "Invalid meal preference: CAVIAR"),
    ],
)
def test_invalid_option_error_names_the_rejected_value(args, message):
    with pytest.raises(ValueError) as exc_info:
        calculate_ancillary_breakdown(*args)
    assert str(exc_info.value) == message
