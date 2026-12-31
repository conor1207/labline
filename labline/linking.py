"""Recognising a linked phone and a spoken link code. The model sees neither."""

import hashlib
import hmac
import re

from labline.interpreter import normalise

# What a phone network sends in place of a number that is withheld or unknown.
# Everyone who hides their number looks the same, so these must never be linked.
_PLACEHOLDERS = {"+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"}
_DIGIT_WORDS = "zero one two three four five six seven eight nine".split()
_FILLER = {"my", "this", "phone", "code", "the", "number", "is", "link"}


def phone_hash(number: str, key: str) -> str | None:
    """None unless it is a real number. The number itself is never kept."""
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number) or number in _PLACEHOLDERS:
        return None
    return hmac.new(key.encode(), number.encode(), hashlib.sha256).hexdigest()


def spoken_link_code(transcript: str) -> str | None:
    """"link four one ..." -> the digits.

    None if this isn't about a link code, and "" if it is but there aren't six digits.
    """
    words = normalise(transcript).split()
    if not words or words[0] != "link":
        return None
    digits = ""
    for word in words[1:]:
        if word in _DIGIT_WORDS:
            digits += str(_DIGIT_WORDS.index(word))
        elif word in ("oh", "o"):
            digits += "0"
        elif word.isascii() and word.isdigit():
            digits += word
        elif word not in _FILLER or digits:
            return None
    if not digits:
        return None
    return digits if len(digits) == 6 else ""
