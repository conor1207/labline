"""SQLite reads and writes. Values are stored as text so precision is kept."""

import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

EntryMethod = Literal["voice", "keypad"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    sample TEXT NOT NULL,
    quantity TEXT NOT NULL,
    value TEXT NOT NULL,
    unit TEXT NOT NULL,
    flag_reason TEXT,
    heard TEXT NOT NULL,
    entry_method TEXT NOT NULL CHECK (entry_method IN ('voice', 'keypad')),
    created_at TEXT NOT NULL,
    removed_at TEXT
);
CREATE INDEX IF NOT EXISTS readings_run ON readings(run_id);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class NewReading:
    sample: str
    quantity: str
    value: Decimal
    unit: str
    flag_reason: str | None
    heard: str
    entry_method: EntryMethod


@dataclass(frozen=True)
class SavedReading(NewReading):
    id: int
    created_at: str
    removed_at: str | None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _saved(row: sqlite3.Row) -> SavedReading:
    return SavedReading(
        sample=row["sample"],
        quantity=row["quantity"],
        value=Decimal(row["value"]),
        unit=row["unit"],
        flag_reason=row["flag_reason"],
        heard=row["heard"],
        entry_method=row["entry_method"],
        id=row["id"],
        created_at=row["created_at"],
        removed_at=row["removed_at"],
    )


class Store:
    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def start_run(self) -> tuple[int, str]:
        """Returns the run id and its six-digit code."""
        while True:
            code = f"{secrets.randbelow(1_000_000):06d}"
            with self._db:
                cursor = self._db.execute(
                    "INSERT INTO runs (code, started_at) VALUES (?, ?) "
                    "ON CONFLICT (code) DO NOTHING RETURNING id",
                    (code, _now()),
                )
                row = cursor.fetchone()
            if row is not None:
                return int(row["id"]), code

    def runs_since(self, moment: datetime) -> int:
        since = moment.astimezone(UTC).isoformat(timespec="milliseconds")
        row = self._db.execute("SELECT COUNT(*) FROM runs WHERE started_at >= ?", (since,))
        return int(row.fetchone()[0])

    def end_run(self, run_id: int) -> None:
        with self._db:
            self._db.execute(
                "UPDATE runs SET ended_at = ? WHERE id = ? AND ended_at IS NULL", (_now(), run_id)
            )

    def ended_at(self, run_id: int) -> str | None:
        row = self._db.execute("SELECT ended_at FROM runs WHERE id = ?", (run_id,)).fetchone()
        return None if row is None else row["ended_at"]

    def save_readings(self, run_id: int, readings: Sequence[NewReading]) -> None:
        """Saves all of them or, if any fails, none of them."""
        now = _now()
        with self._db:  # one transaction: commits at the end, rolls back on an exception
            self._db.executemany(
                "INSERT INTO readings (run_id, sample, quantity, value, unit, flag_reason, "
                "heard, entry_method, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (run_id, r.sample, r.quantity, format(r.value, "f"), r.unit, r.flag_reason,
                     r.heard, r.entry_method, now)
                    for r in readings
                ],
            )  # fmt: skip

    def undo_last(self, run_id: int) -> SavedReading | None:
        """Marks the most recent active reading as removed. Never deletes it."""
        last = self.last_reading(run_id, None, None)
        if last is not None:
            with self._db:
                self._db.execute(
                    "UPDATE readings SET removed_at = ? WHERE id = ?", (_now(), last.id)
                )
        return last

    def readings(self, run_id: int, include_removed: bool = False) -> list[SavedReading]:
        rows = self._db.execute(
            "SELECT * FROM readings WHERE run_id = ? AND (? OR removed_at IS NULL) ORDER BY id",
            (run_id, include_removed),
        )
        return [_saved(row) for row in rows]

    def last_reading(
        self, run_id: int, sample: str | None, quantity: str | None, unit: str | None = None
    ) -> SavedReading | None:
        """The latest active reading. A filter that is None matches everything."""
        row = self._db.execute(
            "SELECT * FROM readings WHERE run_id = :run AND removed_at IS NULL "
            "AND (:sample IS NULL OR sample = :sample COLLATE NOCASE) "
            "AND (:quantity IS NULL OR quantity = :quantity) "
            "AND (:unit IS NULL OR unit = :unit) ORDER BY id DESC LIMIT 1",
            {"run": run_id, "sample": sample, "quantity": quantity, "unit": unit},
        ).fetchone()
        return None if row is None else _saved(row)

    def add_note(self, run_id: int, text: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO notes (run_id, text, created_at) VALUES (?, ?, ?)",
                (run_id, text, _now()),
            )

    def notes(self, run_id: int) -> list[str]:
        rows = self._db.execute("SELECT text FROM notes WHERE run_id = ? ORDER BY id", (run_id,))
        return [row["text"] for row in rows]
