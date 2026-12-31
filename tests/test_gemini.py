import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors, types

from labline import gemini
from labline.gemini import GeminiInterpreter, narrow
from labline.interpreter import (
    Correct,
    InterpreterError,
    InterpreterUnavailable,
    Log,
    Simple,
)
from labline.session import Session, take_turn
from labline.store import Store

UNDO = '{"intent": "undo"}'


def test_narrow_keeps_text_and_drops_empties() -> None:
    request = narrow(
        '{"intent": "log", "readings": [{"value": "15.20", "sample": "A", "quantity": null,'
        ' "unit": ""}], "value": null, "text": ""}'
    )
    assert isinstance(request, Log)
    assert request.readings[0].value == "15.20"
    assert request.readings[0].quantity is None and request.readings[0].unit is None


def test_narrow_drops_an_empty_list() -> None:
    assert narrow('{"intent": "confirm", "readings": []}') == Simple(intent="confirm")


@pytest.mark.parametrize(
    "raw",
    [
        '{"intent": "confirm", "value": "50"}',
        '{"intent": "finish", "value": "50"}',
        '{"intent": "correct", "readings": [{"value": "50"}]}',
        '{"intent": "correct", "value": 50}',
        '{"intent": "log"}',
        '{"intent": "log", "readings": []}',
        "[]",
        "null",
        "not json",
    ],
)
def test_narrow_refuses(raw: str) -> None:
    with pytest.raises(InterpreterError):
        narrow(raw)


class Fake:
    """Plays back a list of answers. An exception in the list is raised."""

    def __init__(self, *answers: str | BaseException | None) -> None:
        self.answers = list(answers)
        self.calls = 0

    async def __call__(self, transcript: str) -> str:
        self.calls += 1
        answer = self.answers.pop(0)
        if answer is None:
            await asyncio.sleep(10)
        if isinstance(answer, BaseException):
            raise answer
        return str(answer)


def interpret(fake: Callable[[str], Awaitable[str]], text: str = "secret words") -> Any:
    return asyncio.run(GeminiInterpreter(fake, timeout=0.01).interpret(text))


def test_first_answer_is_used() -> None:
    fake = Fake(UNDO)
    assert interpret(fake) == Simple(intent="undo")
    assert fake.calls == 1


@pytest.mark.parametrize("first", ["rubbish", None, ConnectionError("boom")])
def test_retries_once(first: str | BaseException | None) -> None:
    fake = Fake(first, UNDO)
    assert interpret(fake) == Simple(intent="undo")
    assert fake.calls == 2


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ("rubbish", InterpreterError),
        (None, InterpreterUnavailable),
        (ConnectionError("secret detail"), InterpreterUnavailable),
        (errors.APIError(429, {"error": {"message": "secret detail"}}), InterpreterUnavailable),
    ],
)
def test_two_failures(answer: str | BaseException | None, error: type[Exception]) -> None:
    fake = Fake(answer, answer)
    with pytest.raises(error) as caught:
        interpret(fake)
    assert type(caught.value) is error
    assert fake.calls == 2
    assert "secret" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_cancel_is_not_swallowed() -> None:
    fake = Fake(asyncio.CancelledError(), UNDO)
    with pytest.raises(asyncio.CancelledError):
        interpret(fake)
    assert fake.calls == 1


def test_a_model_confirm_saves_nothing(tmp_path: Path) -> None:
    store = Store(str(tmp_path / "test.db"))
    session = Session(store)
    log = (
        '{"intent": "log", "readings": '
        '[{"sample": "A", "quantity": "mass", "value": "15", "unit": "g"}]}'
    )
    interpreter = GeminiInterpreter(Fake(log, '{"intent": "confirm"}'))
    asyncio.run(take_turn(session, interpreter, "fifteen grams"))
    asyncio.run(take_turn(session, interpreter, "sounds good"))
    assert store.readings(session.run_id) == []


def test_request_sent_to_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    class Models:
        async def generate_content(self, **kwargs: Any) -> Any:
            sent.update(kwargs)
            parts = [
                types.Part(text="thinking about it", thought=True),
                types.Part(text='{"intent": '),
                types.Part(text='"undo"}'),
            ]
            return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(parts=parts))])

    def client(**kwargs: Any) -> Any:
        sent.update(kwargs)
        return SimpleNamespace(aio=SimpleNamespace(models=Models()))

    monkeypatch.setattr("google.genai.Client", client)
    generate = gemini.gemini_generate("key123", "model123")

    async def once() -> str:
        return await generate("scrap that")

    assert asyncio.run(once()) == '{"intent": "undo"}'
    assert sent["api_key"] == "key123"
    assert sent["model"] == "model123"
    assert sent["contents"] == "scrap that"
    assert sent["http_options"].retry_options.attempts == 1
    config = sent["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == gemini.SCHEMA
    assert config.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
    assert config.temperature is None and config.top_p is None and config.top_k is None


@pytest.mark.parametrize(
    "response",
    [
        SimpleNamespace(candidates=None),
        SimpleNamespace(candidates=[SimpleNamespace(content=None)]),
        SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(parts=None))]),
    ],
)
def test_blocked_reply_is_invalid(monkeypatch: pytest.MonkeyPatch, response: Any) -> None:
    class Models:
        async def generate_content(self, **_: Any) -> Any:
            return response

    monkeypatch.setattr(
        "google.genai.Client",
        lambda **_: SimpleNamespace(aio=SimpleNamespace(models=Models())),
    )
    with pytest.raises(InterpreterError) as caught:
        interpret(gemini.gemini_generate("k", "m"))
    assert type(caught.value) is InterpreterError


def test_correct_with_only_a_unit() -> None:
    assert narrow('{"intent": "correct", "unit": "grams"}') == Correct(
        intent="correct", unit="grams"
    )


def test_schema_uses_only_supported_keywords() -> None:
    supported = {"type", "properties", "required", "enum", "items", "maxItems", "description"}

    def check(node: dict[str, Any]) -> None:
        assert set(node) <= supported
        for child in node.get("properties", {}).values():
            check(child)
        if "items" in node:
            check(node["items"])

    check(gemini.SCHEMA)


@pytest.mark.parametrize("status", [400, 403, 404, 429])
def test_the_status_number_is_reported(status: int) -> None:
    error = errors.APIError(status, {"error": {"message": "secret detail"}})
    with pytest.raises(InterpreterUnavailable) as caught:
        interpret(Fake(error, error))
    assert caught.value.status == status
    assert str(caught.value) == f"no answer (APIError {status})"
