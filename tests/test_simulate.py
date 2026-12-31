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


def run(lines: list[str], db: Path, monkeypatch: pytest.MonkeyPatch, *flags: str) -> None:
    typed = iter(lines)

    def fake_input(_: str) -> str:
        try:
            return next(typed)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake_input)
    simulate.main(["--db", str(db), *flags])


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


def test_gemini_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    used: list[tuple[str, str]] = []

    def fake_generate(key: str, model: str) -> object:
        used.append((key, model))

        async def generate(transcript: str) -> str:
            return '{"intent": "help"}'

        return generate

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("GEMINI_MODEL", "m")
    monkeypatch.setattr("labline.gemini.gemini_generate", fake_generate)
    run(["what on earth do I do"], tmp_path / "sim.db", monkeypatch, "--gemini")
    assert used == [("k", "m")]
    assert "Tell me a sample, a quantity" in capsys.readouterr().out


def test_gemini_without_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match=r"\.env"):
        run([], tmp_path / "sim.db", monkeypatch, "--gemini")


def test_no_key_is_read_without_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden() -> None:
        raise AssertionError("settings were read")

    monkeypatch.setattr("simulate.load_settings", forbidden)
    run([], tmp_path / "sim.db", monkeypatch)
