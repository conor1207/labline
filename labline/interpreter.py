"""Turns a transcript into one structured request.

The request says what the caller seems to want. It never saves anything.
"""

import re
from collections.abc import Mapping
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

# A plain number as text. Rules out NaN, exponents and absurd lengths.
_VALUE_PATTERN = r"^-?[0-9]{1,9}(\.[0-9]{1,6})?$"
Value = Annotated[str, Field(pattern=_VALUE_PATTERN)]
Name = Annotated[str, Field(min_length=1, max_length=40)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class ReadingFields(_Model):
    value: Value
    sample: Name | None = None
    quantity: Name | None = None
    unit: Name | None = None


class Log(_Model):
    intent: Literal["log"]
    readings: Annotated[list[ReadingFields], Field(min_length=1, max_length=3)]


class Correct(_Model):
    intent: Literal["correct"]
    sample: Name | None = None
    quantity: Name | None = None
    value: Value | None = None
    unit: Name | None = None


class Query(_Model):
    intent: Literal["query"]
    sample: Name | None = None
    quantity: Name | None = None


class Note(_Model):
    intent: Literal["note"]
    text: Annotated[str, Field(min_length=1, max_length=500)]


class Simple(_Model):
    intent: Literal["confirm", "reject", "undo", "repeat", "help", "finish", "unclear"]


Request = Annotated[Log | Correct | Query | Note | Simple, Field(discriminator="intent")]
_ADAPTER: TypeAdapter[Request] = TypeAdapter(Request)


class InterpreterError(Exception):
    """The transcript could not be turned into a valid request."""


class InterpreterUnavailable(InterpreterError):
    """No answer at all: network or API trouble, a rate limit or a timeout."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status  # the HTTP status, if the API sent one


def parse_request(raw: str) -> Request:
    try:
        return _ADAPTER.validate_json(raw)
    except ValidationError as error:
        # Not the raw output: it can hold the caller's words.
        raise InterpreterError(f"{error.error_count()} problem(s) in model output") from None


class Interpreter(Protocol):
    async def interpret(self, transcript: str) -> Request: ...


def is_value(text: str) -> bool:
    return re.fullmatch(_VALUE_PATTERN[1:-1], text) is not None


def normalise(text: str) -> str:
    """Lower case, straight apostrophes, no other punctuation, single spaces."""
    return " ".join(re.sub(r"[^\w']+", " ", text.replace("’", "'").lower()).split())


class FakeInterpreter:
    """Looks phrases up in a table. For tests and the typed simulator."""

    def __init__(self, phrases: Mapping[str, Request]) -> None:
        self._phrases = {normalise(phrase): request for phrase, request in phrases.items()}

    async def interpret(self, transcript: str) -> Request:
        try:
            return self._phrases[normalise(transcript)]
        except KeyError:
            raise InterpreterError("unknown phrase") from None
