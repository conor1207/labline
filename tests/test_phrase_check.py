import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from labline.interpreter import (
    InterpreterError,
    InterpreterUnavailable,
    Request,
    parse_request,
)
from labline.phrase_check import (
    PHRASES_FILE,
    Phrase,
    load_phrases,
    main,
    matches,
    missing_readings,
    run,
    wrong_number,
    wrong_units,
)


def request(**data: object) -> Request:
    return parse_request(json.dumps(data))


def log(*readings: dict[str, str]) -> Request:
    return request(intent="log", readings=list(readings))


A15 = log({"sample": "A", "quantity": "mass", "value": "15", "unit": "grams"})


@pytest.mark.parametrize(
    "actual",
    [
        A15,
        log({"sample": "sample a", "quantity": "Mass", "value": "15", "unit": "g"}),
        log({"sample": "A", "value": "15", "unit": "grams"}),
    ],
)
def test_matches(actual: Request) -> None:
    assert matches(A15, actual)
    assert not wrong_number(A15, actual) and not wrong_units(A15, actual)


@pytest.mark.parametrize(
    ("actual", "number", "unit", "missing"),
    [
        (log({"sample": "A", "value": "50", "unit": "g"}), True, False, False),
        (log({"sample": "A", "value": "15.0", "unit": "g"}), True, False, False),
        (log({"sample": "A", "value": "15", "unit": "mg"}), False, True, False),
        (log({"sample": "A", "value": "15"}), False, True, False),
        (log({"sample": "B", "value": "15", "unit": "g"}), False, False, False),
        (request(intent="correct", sample="A", value="15", unit="g"), False, False, False),
        (request(intent="unclear"), False, False, True),
    ],
)
def test_misses(actual: Request, number: bool, unit: bool, missing: bool) -> None:
    assert not matches(A15, actual)
    assert wrong_number(A15, actual) is number
    assert wrong_units(A15, actual) is unit
    assert missing_readings(A15, actual) is missing


def test_an_invented_value_is_a_wrong_number() -> None:
    expected = request(intent="correct", unit="grams")
    assert wrong_number(expected, request(intent="correct", value="15", unit="grams"))


def test_note_and_query() -> None:
    note = request(intent="note", text="The crucible is cracked.")
    assert matches(note, request(intent="note", text="the crucible is cracked"))
    query = request(intent="query", sample="A", quantity="mass")
    assert not matches(query, request(intent="query", sample="A"))


class Scripted:
    def __init__(self, answers: list[Request | Exception]) -> None:
        self.answers = answers

    async def interpret(self, transcript: str) -> Request:
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def passed(answers: Sequence[Request | Exception]) -> bool:
    phrases = [Phrase(f"phrase {i}", A15) for i in range(len(answers))]
    return asyncio.run(run(Scripted(list(answers)), phrases, delay=0)).passed


def test_pass_rule() -> None:
    other_sample = log({"sample": "B", "value": "15", "unit": "g"})
    assert passed([A15] * 19 + [other_sample])  # 95%
    assert not passed([A15] * 18 + [other_sample] * 2)
    assert not passed([A15] * 39 + [log({"sample": "A", "value": "50", "unit": "g"})])
    assert not passed([A15] * 39 + [log({"sample": "A", "value": "15", "unit": "mg"})])
    assert not passed([A15] * 39 + [InterpreterError("bad")])
    assert not passed([A15] * 39 + [InterpreterUnavailable("rate limit")])


def test_report_counts_unavailable_separately() -> None:
    answers: list[Request | Exception] = [A15, InterpreterUnavailable("x")]
    phrases = [Phrase("one", A15), Phrase("two", A15)]
    report = asyncio.run(run(Scripted(answers), phrases, delay=0))
    assert (report.correct, report.answered, report.not_run) == (1, 1, 1)
    assert "not run: 1" in str(report)


def test_phrase_file() -> None:
    phrases = load_phrases(PHRASES_FILE)
    assert len(phrases) >= 40
    assert len({p.say for p in phrases}) == len(phrases)
    intents = {p.expect.intent for p in phrases}
    assert intents == {
        "log", "correct", "confirm", "reject", "undo",
        "query", "note", "repeat", "help", "finish", "unclear",
    }  # fmt: skip


def test_main_needs_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match=r"\.env"):
        main([])


def test_invalid_output_is_never_correct() -> None:
    phrases = [Phrase("pizza", request(intent="unclear"))]
    report = asyncio.run(run(Scripted([InterpreterError("bad")]), phrases, delay=0))
    assert (report.correct, report.answered) == (0, 1)
    assert not report.passed


@pytest.mark.parametrize(("status", "asked"), [(400, 1), (403, 1), (404, 1), (429, 3), (None, 3)])
def test_stops_early_only_when_retrying_cannot_help(status: int | None, asked: int) -> None:
    error = InterpreterUnavailable("x", status)
    interpreter = Scripted([error, error, error])
    phrases = [Phrase(str(i), A15) for i in range(3)]
    report = asyncio.run(run(interpreter, phrases, delay=0))
    assert 3 - len(interpreter.answers) == asked
    assert report.not_run == 3 and not report.passed
