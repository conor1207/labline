from decimal import Decimal

import pytest

from labline.speech import read_back, say_code, say_number, say_value


@pytest.mark.parametrize(
    ("value", "unit", "spoken"),
    [
        ("15", "g", "fifteen, one five, grams"),
        ("50", "g", "fifty, five zero, grams"),
        ("15.2", "g", "fifteen point two, one five point two, grams"),
        ("15.20", "g", "fifteen point two zero, one five point two zero, grams"),
        ("0.05", "g", "zero point zero five, grams"),
        ("-20", "°C", "minus twenty, minus two zero, degrees Celsius"),
        ("-0.5", "°C", "minus zero point five, degrees Celsius"),
        ("1", "g", "one, gram"),
        ("1.0", "g", "one point zero, grams"),
        ("0.000001", "g", "zero point zero zero zero zero zero one, grams"),
        ("0.0000001", "g", "zero point zero zero zero zero zero zero one, grams"),
    ],
)
def test_say_value(value: str, unit: str, spoken: str) -> None:
    assert say_value(Decimal(value), unit) == spoken


@pytest.mark.parametrize(
    ("value", "spoken"),
    [
        ("0", "zero"),
        ("42", "forty-two"),
        ("100", "one hundred"),
        ("850", "eight hundred and fifty"),
        ("1600", "one thousand six hundred"),
        ("1000005", "one million and five"),
        ("999999999", "nine hundred and ninety-nine million "
         "nine hundred and ninety-nine thousand nine hundred and ninety-nine"),
    ],
)
def test_say_number(value: str, spoken: str) -> None:
    assert say_number(Decimal(value)) == spoken


def test_read_back_puts_the_value_first() -> None:
    assert read_back("A", "mass", Decimal("15"), "g") == "Fifteen, one five, grams. Mass, sample A."


def test_say_code() -> None:
    assert say_code("417093") == "four one seven, zero nine three"
