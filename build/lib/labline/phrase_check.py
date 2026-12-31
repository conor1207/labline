"""Runs tests/phrases.jsonl against real Gemini and reports accuracy.

    python -m labline.phrase_check

The phrases are made up, so printing them and the answers is safe.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from labline import gemini
from labline.checks import quantity_for_unit, resolve_quantity, resolve_unit
from labline.config import ConfigError, load_settings
from labline.interpreter import (
    Correct,
    Interpreter,
    InterpreterError,
    InterpreterUnavailable,
    Log,
    Note,
    Query,
    ReadingFields,
    Request,
    normalise,
    parse_request,
)

PHRASES_FILE = Path(__file__).parent.parent / "tests" / "phrases.jsonl"
TARGET = 0.95
# A bad request, key or model name: every other phrase would fail the same way.
HOPELESS = {400, 401, 403, 404}


@dataclass(frozen=True)
class Phrase:
    say: str
    expect: Request


def load_phrases(path: Path) -> list[Phrase]:
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    return [Phrase(row["say"], parse_request(json.dumps(row["expect"]))) for row in rows]


def _readings(request: Request) -> list[ReadingFields | Correct]:
    if isinstance(request, Log):
        return list(request.readings)
    return [request] if isinstance(request, Correct) else []


def _sample(name: str | None) -> str | None:
    return None if name is None else name.lower().removeprefix("sample").strip()


def _unit(name: str | None) -> str | None:
    return None if name is None else resolve_unit(name) or name.lower()


def _quantity(name: str | None, unit: str | None) -> str | None:
    """A quantity the unit already implies counts as said."""
    if name is not None:
        return resolve_quantity(name) or name.lower()
    known = resolve_unit(unit) if unit else None
    return quantity_for_unit(known) if known else None


def _fields(reading: ReadingFields | Correct) -> tuple[str | None, ...]:
    return (
        _sample(reading.sample),
        _quantity(reading.quantity, reading.unit),
        reading.value,  # as text: "15.2" is not "15.20"
        _unit(reading.unit),
    )


def matches(expected: Request, actual: Request) -> bool:
    if expected.intent != actual.intent:
        return False
    if isinstance(expected, Note) and isinstance(actual, Note):
        return normalise(expected.text) == normalise(actual.text)
    if isinstance(expected, Query) and isinstance(actual, Query):
        same_sample = _sample(expected.sample) == _sample(actual.sample)
        return same_sample and _quantity(expected.quantity, None) == _quantity(
            actual.quantity, None
        )
    return [_fields(r) for r in _readings(expected)] == [_fields(r) for r in _readings(actual)]


def wrong_number(expected: Request, actual: Request) -> bool:
    """Any value in the answer that isn't the expected value in the same place."""
    wanted = [r.value for r in _readings(expected)]
    got = [r.value for r in _readings(actual)]
    return any(
        value is not None and (i >= len(wanted) or wanted[i] != value)
        for i, value in enumerate(got)
    )


def wrong_units(expected: Request, actual: Request) -> bool:
    pairs = zip(_readings(expected), _readings(actual), strict=False)
    return any(_unit(want.unit) != _unit(got.unit) for want, got in pairs)


def missing_readings(expected: Request, actual: Request) -> bool:
    wanted = sum(r.value is not None for r in _readings(expected))
    return sum(r.value is not None for r in _readings(actual)) < wanted


@dataclass
class Report:
    correct: int = 0
    answered: int = 0
    not_run: int = 0
    wrong_numbers: int = 0
    wrong_units: int = 0
    missing_readings: int = 0
    seconds: list[float] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def accuracy(self) -> float:
        return self.correct / self.answered if self.answered else 0.0

    @property
    def passed(self) -> bool:
        serious = self.wrong_numbers + self.wrong_units + self.missing_readings + self.not_run
        return self.accuracy >= TARGET and not serious

    def __str__(self) -> str:
        lines = [
            *self.failures,
            f"accuracy: {self.accuracy:.1%} ({self.correct} of {self.answered})",
            f"wrong numbers: {self.wrong_numbers}  wrong units: {self.wrong_units}  "
            f"missing readings: {self.missing_readings}  not run: {self.not_run}",
        ]
        if self.seconds:
            lines.append(
                f"reply time: median {statistics.median(self.seconds):.2f} s, "
                f"slowest {max(self.seconds):.2f} s"
            )
        lines.append("PASS" if self.passed else "FAIL")
        return "\n".join(lines)


async def run(interpreter: Interpreter, phrases: list[Phrase], delay: float) -> Report:
    report = Report()
    for number, phrase in enumerate(phrases):
        if number:
            await asyncio.sleep(delay)  # stay inside the free tier's rate limit
        started = time.perf_counter()
        invalid = False
        try:
            actual = await interpreter.interpret(phrase.say)
        except InterpreterUnavailable as error:
            report.not_run += 1
            report.failures.append(f"NOT RUN {phrase.say!r}: {error}")
            if error.status in HOPELESS:
                report.not_run += len(phrases) - number - 1
                report.failures.append("Stopped: check the key and model name in .env.")
                break
            continue
        except InterpreterError as error:
            # The session would say "Sorry", which is safe but still a miss.
            actual, invalid = parse_request('{"intent": "unclear"}'), True
            report.failures.append(f"INVALID {phrase.say!r}: {error}")
        report.seconds.append(time.perf_counter() - started)
        report.answered += 1
        if not invalid and matches(phrase.expect, actual):
            report.correct += 1
            continue
        report.wrong_numbers += wrong_number(phrase.expect, actual)
        report.wrong_units += wrong_units(phrase.expect, actual)
        report.missing_readings += missing_readings(phrase.expect, actual)
        report.failures.append(
            f"MISS {phrase.say!r}\n  expected {phrase.expect}\n  got      {actual}"
        )
    return report


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Measure how well Gemini understands.")
    parser.add_argument("--delay", type=float, default=4.0, help="seconds between phrases")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as error:
        raise SystemExit(str(error)) from None
    generate = gemini.gemini_generate(settings.gemini_api_key, settings.gemini_model)
    phrases = load_phrases(PHRASES_FILE)
    print(f"Running {len(phrases)} phrases against {settings.gemini_model}...")
    report = asyncio.run(run(gemini.GeminiInterpreter(generate), phrases, args.delay))
    print(report)
    sys.exit(0 if report.passed else 1)


if __name__ == "__main__":
    main()
