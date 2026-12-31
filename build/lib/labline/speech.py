"""Exact wording for numbers and read-backs. Pure functions, no network."""

from decimal import Decimal

_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()

# unit -> (spoken for exactly 1, spoken otherwise)
UNIT_NAMES: dict[str, tuple[str, str]] = {
    "°C": ("degree Celsius", "degrees Celsius"),
    "K": ("kelvin", "kelvin"),
    "mg": ("milligram", "milligrams"),
    "g": ("gram", "grams"),
    "kg": ("kilogram", "kilograms"),
    "mbar": ("millibar", "millibar"),
    "bar": ("bar", "bar"),
    "Pa": ("pascal", "pascals"),
    "kPa": ("kilopascal", "kilopascals"),
    "ohm": ("ohm", "ohms"),
    "kilohm": ("kilohm", "kilohms"),
    "megohm": ("megohm", "megohms"),
    "s": ("second", "seconds"),
    "min": ("minute", "minutes"),
    "h": ("hour", "hours"),
    "nm": ("nanometre", "nanometres"),
    "µm": ("micrometre", "micrometres"),
    "mm": ("millimetre", "millimetres"),
    "cm": ("centimetre", "centimetres"),
}


def _below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} hundred")
    if rest:
        tens, ones = divmod(rest, 10)
        if rest < 20:
            parts.append(_ONES[rest])
        else:
            parts.append(_TENS[tens] + (f"-{_ONES[ones]}" if ones else ""))
    return " and ".join(parts)


def _say_integer(n: int) -> str:
    if n == 0:
        return "zero"
    if n >= 10**9:
        return _digits(str(n))
    millions, rest = divmod(n, 10**6)
    thousands, units = divmod(rest, 1000)
    parts = []
    if millions:
        parts.append(f"{_below_thousand(millions)} million")
    if thousands:
        parts.append(f"{_below_thousand(thousands)} thousand")
    if units:
        joiner = "and " if parts and units < 100 else ""
        parts.append(joiner + _below_thousand(units))
    return " ".join(parts)


def _digits(text: str) -> str:
    return " ".join("point" if c == "." else _ONES[int(c)] for c in text)


def _split(value: Decimal) -> tuple[str, str, str]:
    """Sign word, whole part and decimal part. format 'f' avoids exponents."""
    text = format(value, "f")
    sign = "minus " if text.startswith("-") else ""
    whole, _, fraction = text.lstrip("-").partition(".")
    return sign, whole, fraction


def say_number(value: Decimal) -> str:
    sign, whole, fraction = _split(value)
    words = sign + _say_integer(int(whole))
    return f"{words} point {_digits(fraction)}" if fraction else words


def say_value(value: Decimal, unit: str) -> str:
    """The number, then its digits unless they sound the same, then the unit."""
    sign, whole, fraction = _split(value)
    number = say_number(value)
    digits = sign + _digits(f"{int(whole)}.{fraction}" if fraction else str(int(whole)))
    singular, plural = UNIT_NAMES[unit]
    unit_name = singular if whole.lstrip("0") == "1" and not fraction else plural
    parts = [number, unit_name] if digits == number else [number, digits, unit_name]
    return ", ".join(parts)


def capitalise(text: str) -> str:
    """Upper-case the first letter only. str.capitalize would lower the rest."""
    return text[:1].upper() + text[1:]


def read_back(sample: str, quantity: str, value: Decimal, unit: str) -> str:
    """Value first, so that an interrupting caller has already heard it."""
    return f"{capitalise(say_value(value, unit))}. {capitalise(quantity)}, sample {sample}."


def say_code(code: str) -> str:
    return f"{_digits(code[:3])}, {_digits(code[3:])}"
