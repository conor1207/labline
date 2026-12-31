"""Recognising a linked phone and a spoken link code. The model sees neither."""

import hashlib
import hmac
import re

from labline.interpreter import normalise

# What a phone network sends in place of a number that is withheld or unknown.
# Everyone who hides their number looks the same, so these must never be linked.
_PLACEHOLDERS = {"+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"}
_DIGIT_WORDS = "zero one two three four five six seven eight nine".split()
_FILLER = {"my", "this", "phone", "code", "the", "number", "is", "link", "to"}
_POLITE = {"ok", "okay", "please", "yes", "hi", "hey", "thank", "thanks", "you"}
# Ways of saying digits that are not read here. Better to ask again than to guess.
_OTHER_NUMBERS = set(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty "
    "thirty forty fifty sixty seventy eighty ninety hundred thousand double triple".split()
)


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
    while words and words[0] in _POLITE:
        words.pop(0)
    while words and words[-1] in _POLITE:
        words.pop()
    if not words or words[0] != "link":
        return None
    digits = ""
    unread = False
    for word in words[1:]:
        if word in _DIGIT_WORDS:
            digits += str(_DIGIT_WORDS.index(word))
        elif word in ("oh", "o"):
            digits += "0"
        elif word.isascii() and word.isdigit():
            digits += word
        elif word in _OTHER_NUMBERS:
            unread = True
        elif word not in _FILLER or digits:
            # A whole code already heard must not go on to the model.
            return "" if len(digits) >= 6 else None
    if unread:
        return ""
    if not digits:
        return None
    return digits if len(digits) == 6 else ""
