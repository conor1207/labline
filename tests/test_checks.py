from decimal import Decimal

import pytest

from labline.checks import check, quantity_for_unit, resolve_quantity, resolve_unit


@pytest.mark.parametrize(
    ("quantity", "value", "unit"),
    [
        ("temperature", "-300", "°C"),
        ("temperature", "-0.01", "K"),
        ("mass", "0", "g"),
        ("mass", "-1", "kg"),
        ("length", "0", "mm"),
        ("pressure", "-1", "bar"),
        ("resistance", "-1", "ohm"),
        ("time", "-1", "s"),
    ],
)
def test_impossible_values_are_errors(quantity: str, value: str, unit: str) -> None:
    assert check(quantity, Decimal(value), unit, None).error is not None


@pytest.mark.parametrize(
    ("quantity", "value", "unit"),
    [
        ("temperature", "-273.15", "°C"),
        ("temperature", "0", "K"),
        ("temperature", "1600.01", "°C"),
        ("temperature", "1873.16", "K"),
        ("mass", "0.09", "mg"),
        ("mass", "5001", "g"),
        ("pressure", "10.1", "bar"),
        ("pressure", "10001", "mbar"),
        ("resistance", "101", "megohm"),
        ("time", "73", "h"),
        ("length", "0.9", "nm"),
        ("length", "101", "cm"),
    ],
)
def test_unusual_values_are_warnings(quantity: str, value: str, unit: str) -> None:
    result = check(quantity, Decimal(value), unit, None)
    assert result.error is None
    assert len(result.warnings) == 1


@pytest.mark.parametrize(
    ("quantity", "value", "unit"),
    [
        ("temperature", "-200", "°C"),
        ("temperature", "1600", "°C"),
        ("temperature", "1873.15", "K"),
        ("mass", "0.1", "mg"),
        ("mass", "5", "kg"),
        ("pressure", "0", "Pa"),
        ("pressure", "1000000", "Pa"),
        ("pressure", "1000", "kPa"),
        ("resistance", "0", "ohm"),
        ("resistance", "100000", "kilohm"),
        ("time", "4320", "min"),
        ("length", "1", "nm"),
        ("length", "100", "cm"),
        ("length", "1", "µm"),
    ],
)
def test_normal_values_are_clean(quantity: str, value: str, unit: str) -> None:
    result = check(quantity, Decimal(value), unit, None)
    assert result.error is None
    assert result.warnings == ()


@pytest.mark.parametrize(
    ("value", "previous", "warning"),
    [
        ("50", "15", "That's over three times your last reading of fifteen."),
        ("45", "15", "That's exactly three times your last reading of fifteen."),
        ("5", "15", "That's exactly a third of your last reading of fifteen."),
        ("1.5", "15", "That's under a third of your last reading of fifteen."),
    ],
)
def test_sudden_jump_is_flagged(value: str, previous: str, warning: str) -> None:
    assert check("mass", Decimal(value), "g", Decimal(previous)).warnings == (warning,)


@pytest.mark.parametrize(
    ("quantity", "value", "unit", "previous"),
    [
        ("mass", "16", "g", "15"),
        ("mass", "44.9", "g", "15"),
        ("temperature", "50", "°C", "-10"),
        ("temperature", "50", "°C", "0"),
        ("temperature", "-50", "°C", "10"),
    ],
)
def test_no_jump(quantity: str, value: str, unit: str, previous: str) -> None:
    assert check(quantity, Decimal(value), unit, Decimal(previous)).warnings == ()


@pytest.mark.parametrize(
    ("spoken", "unit"),
    [
        ("grams", "g"),
        ("grammes", "g"),
        ("kilo", "kg"),
        ("kilos", "kg"),
        ("G", "g"),
        ("degrees Celsius", "°C"),
        ("celsius", "°C"),
        ("kelvin", "K"),
        ("millibar", "mbar"),
        ("Pa", "Pa"),
        ("kilopascals", "kPa"),
        ("Ohms", "ohm"),
        ("Ω", "ohm"),
        ("megohms", "megohm"),
        ("minutes", "min"),
        ("microns", "µm"),
        ("\u00b5m", "µm"),
        ("\u03bcm", "µm"),
        ("millimetres", "mm"),
        ("millimeters", "mm"),
    ],
)
def test_resolve_unit(spoken: str, unit: str) -> None:
    assert resolve_unit(spoken) == unit


def test_unknown_names() -> None:
    assert resolve_unit("furlongs") is None
    assert resolve_quantity("charisma") is None


def test_ambiguous_symbol_is_not_guessed() -> None:
    # "MΩ" is mega and "mΩ" is milli, a factor of a billion apart.
    assert resolve_unit("MΩ") == "megohm"
    assert resolve_unit("mΩ") is None


def test_resolve_quantity_and_unit_owner() -> None:
    assert resolve_quantity(" Temperature ") == "temperature"
    assert resolve_quantity("weight") == "mass"
    assert quantity_for_unit("bar") == "pressure"
    assert quantity_for_unit("K") == "temperature"
