import asyncio
import json
from typing import Any

import pytest

from labline.interpreter import (
    Correct,
    FakeInterpreter,
    InterpreterError,
    Log,
    Simple,
    parse_request,
)


def log(**fields: Any) -> str:
    return json.dumps({"intent": "log", "readings": [{"value": "15", **fields}]})


def test_value_text_is_kept_exactly() -> None:
    request = parse_request(log(value="15.20", sample="A", quantity="mass", unit="grams"))
    assert isinstance(request, Log)
    assert request.readings[0].value == "15.20"


@pytest.mark.parametrize(
    "value",
    ["NaN", "Infinity", "1e5", "", "fifteen", "1234567890", "1.1234567", ".5", "1,5", "١٥", "15\n",
     15, 15.2, None],
)  # fmt: skip
def test_bad_values_are_refused(value: object) -> None:
    with pytest.raises(InterpreterError):
        parse_request(log(value=value))


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        "[]",
        '{"intent": "launch"}',
        '{"intent": "confirm", "save": true}',
        '{"intent": "log", "readings": []}',
        json.dumps({"intent": "log", "readings": [{"value": "1"}] * 4}),
        '{"intent": "note", "text": ""}',
        json.dumps({"intent": "note", "text": "x" * 501}),
    ],
)
def test_malformed_output_is_refused(raw: str) -> None:
    with pytest.raises(InterpreterError):
        parse_request(raw)


def test_correct_fields_are_optional() -> None:
    assert parse_request('{"intent": "correct", "value": "15.2"}') == Correct(
        intent="correct", value="15.2"
    )


def test_fake_ignores_case_and_punctuation() -> None:
    finish = Simple(intent="finish")
    fake = FakeInterpreter({"That's everything.": finish})
    assert asyncio.run(fake.interpret("that's  EVERYTHING")) == finish
    with pytest.raises(InterpreterError):
        asyncio.run(fake.interpret("something else"))
