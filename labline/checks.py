"""Units, ranges and sudden jumps. Pure functions, no network.

QUANTITIES is the one table to edit when a range or unit changes.
"""

import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from labline.speech import UNIT_NAMES, say_number


@dataclass(frozen=True)
class CheckResult:
    error: str | None  # hard failure, cannot be saved
    warnings: tuple[str, ...]  # soft failures, spoken and stored as the flag


@dataclass(frozen=True)
class Quantity:
    units: dict[str, Decimal]  # unit -> how many base units it is worth
    soft_low: Decimal  # limits are in the first unit listed
    soft_high: Decimal
    hard_low: Decimal
    zero_allowed: bool  # whether hard_low itself is a possible value
    hard_message: str


_KELVIN_OFFSET = Decimal("273.15")
_NEGATIVE = "can't be below zero"
_NOT_POSITIVE = "has to be above zero"

QUANTITIES: dict[str, Quantity] = {
    # Celsius also needs an offset, added in _to_base.
    "temperature": Quantity(
        {"K": Decimal(1), "°C": Decimal(1)},
        Decimal("73.15"), Decimal("1873.15"), Decimal(0), True, "can't be below absolute zero",
    ),
    "mass": Quantity(
        {"mg": Decimal(1), "g": Decimal(1000), "kg": Decimal(1000000)},
        Decimal("0.1"), Decimal(5_000_000), Decimal(0), False, _NOT_POSITIVE,
    ),
    "pressure": Quantity(
        {"Pa": Decimal(1), "kPa": Decimal(1000), "mbar": Decimal(100), "bar": Decimal(100000)},
        Decimal(0), Decimal(1_000_000), Decimal(0), True, _NEGATIVE,
    ),
    "resistance": Quantity(
        {"ohm": Decimal(1), "kilohm": Decimal(1000), "megohm": Decimal(1000000)},
        Decimal(0), Decimal(100_000_000), Decimal(0), True, _NEGATIVE,
    ),
    "time": Quantity(
        {"s": Decimal(1), "min": Decimal(60), "h": Decimal(3600)},
        Decimal(0), Decimal(259_200), Decimal(0), True, _NEGATIVE,
    ),
    "length": Quantity(
        {"nm": Decimal(1), "µm": Decimal(1000), "mm": Decimal(1000000), "cm": Decimal(10000000)},
        Decimal(1), Decimal(1_000_000_000), Decimal(0), False, _NOT_POSITIVE,
    ),
}

_QUANTITY_ALIASES = {
    "temp": "temperature", "weight": "mass", "duration": "time",
    "thickness": "length", "width": "length", "height": "length",
}  # fmt: skip


def _nfkc(text: str) -> str:
    # NFKC folds both Unicode micro signs and both ohm signs together.
    return " ".join(unicodedata.normalize("NFKC", text).split())


# Case matters for these: MΩ is mega, mΩ is milli.
_SYMBOLS = {_nfkc(unit): unit for q in QUANTITIES.values() for unit in q.units} | {
    "Ω": "ohm", "kΩ": "kilohm", "MΩ": "megohm", "C": "°C",
}  # fmt: skip

_UNIT_ALIASES = {
    "celsius": "°C", "degree c": "°C", "degrees c": "°C", "centigrade": "°C",
    "degrees centigrade": "°C", "kelvins": "K", "degrees kelvin": "K",
    "grammes": "g", "kilo": "kg", "kilos": "kg",
    "millibars": "mbar", "bars": "bar",
    "kiloohm": "kilohm", "kiloohms": "kilohm", "megaohm": "megohm", "megaohms": "megohm",
    "sec": "s", "secs": "s", "mins": "min", "hr": "h", "hrs": "h",
    "micron": "µm", "microns": "µm", "um": "µm",
    "nanometer": "nm", "nanometers": "nm", "micrometer": "µm", "micrometers": "µm",
    "millimeter": "mm", "millimeters": "mm", "centimeter": "cm", "centimeters": "cm",
}  # fmt: skip
_UNIT_ALIASES |= {name.lower(): unit for unit, names in UNIT_NAMES.items() for name in names}
_UNIT_ALIASES |= {unit.lower(): unit for unit in UNIT_NAMES if unit not in ("K", "°C")}


def resolve_quantity(text: str) -> str | None:
    name = _nfkc(text).lower()
    name = _QUANTITY_ALIASES.get(name, name)
    return name if name in QUANTITIES else None


def resolve_unit(text: str) -> str | None:
    clean = _nfkc(text)
    return _SYMBOLS.get(clean) or _UNIT_ALIASES.get(clean.lower())


def quantity_for_unit(unit: str) -> str:
    return next(name for name, quantity in QUANTITIES.items() if unit in quantity.units)


def _either(names: list[str]) -> str:
    return f"{', '.join(names[:-1])} or {names[-1]}"


def say_quantities() -> str:
    return f"I can log {_either(list(QUANTITIES))}."


def say_units(quantity: str) -> str:
    names = [UNIT_NAMES[unit][1] for unit in QUANTITIES[quantity].units]
    return f"I can log {quantity} in {_either(names)}."


def _to_base(value: Decimal, unit: str, quantity: Quantity) -> Decimal:
    offset = _KELVIN_OFFSET if unit == "°C" else Decimal(0)
    return value * quantity.units[unit] + offset


def _jump_warning(value: Decimal, previous: Decimal | None) -> str | None:
    if previous is None or value <= 0 or previous <= 0:
        return None
    if value >= previous * 3:
        size = "exactly three times" if value == previous * 3 else "over three times"
    elif value * 3 <= previous:
        size = "exactly a third of" if value * 3 == previous else "under a third of"
    else:
        return None
    return f"That's {size} your last reading of {say_number(previous)}."


def check(quantity: str, value: Decimal, unit: str, previous: Decimal | None) -> CheckResult:
    """previous is the last saved value for the same sample, quantity and unit."""
    rules = QUANTITIES[quantity]
    if unit not in rules.units:
        return CheckResult(say_units(quantity), ())

    base = _to_base(value, unit, rules)
    if base < rules.hard_low or (base == rules.hard_low and not rules.zero_allowed):
        return CheckResult(f"{quantity.capitalize()} {rules.hard_message}.", ())

    warnings = []
    if base < rules.soft_low:
        warnings.append(f"That's unusually low for {quantity}.")
    elif base > rules.soft_high:
        warnings.append(f"That's unusually high for {quantity}.")
    jump = _jump_warning(value, previous)
    if jump:
        warnings.append(jump)
    return CheckResult(None, tuple(warnings))
