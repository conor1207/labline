import re
import sqlite3
from pathlib import Path

import pytest

import simulate

EXAMPLE = [
    "Sample A, mass, fifteen grams.",
    "Yes.",
    "Sample A, mass, fifty grams.",
    "No, fifteen point two.",
    "Yes. That's everything.",
]


def run(lines: list[str], db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    typed = iter(lines)

    def fake_input(_: str) -> str:
        try:
            return next(typed)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake_input)
    simulate.main(["--db", str(db)])


def values(db: Path) -> list[str]:
    rows = sqlite3.connect(db).execute("SELECT value FROM readings ORDER BY id")
    return [row[0] for row in rows]


def test_example_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "sim.db"
    run(EXAMPLE, db, monkeypatch)
    output = capsys.readouterr().out
    assert re.search(r"Run code: \d{6}", output)
    assert "That's over three times your last reading of fifteen. Is it right?" in output
    assert values(db) == ["15", "15.2"]


def test_json_line_and_hang_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "sim.db"
    line = (
        '{"intent": "log", "readings": '
        '[{"sample": "A", "quantity": "temperature", "value": "-300", "unit": "°C"}]}'
    )
    run([line, "{broken", "Yes"], db, monkeypatch)
    output = capsys.readouterr().out
    assert "can't be below absolute zero" in output
    assert "Sorry, I didn't catch that." in output
    assert values(db) == []
