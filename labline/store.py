"""SQLite reads and writes. Values are stored as text so precision is kept."""

import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
-- One row per linking. Unlinking blanks the hash; the browser keeps its history.
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY,
    phone_hash TEXT UNIQUE,
    browser_hash TEXT NOT NULL,
    last_used_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS link_codes (
    code TEXT PRIMARY KEY,
    browser_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL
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


CODE_LIFETIME = timedelta(minutes=10)
# No 1 or 2: typing a link code must never mean "yes" or "type the value".
LINK_DIGITS = "03456789"


@dataclass(frozen=True)
class Run:
    id: int
    code: str
    started_at: str
    ended_at: str | None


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


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def _now() -> str:
    return _stamp(datetime.now(UTC))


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
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(runs)")}
        if "link_id" not in columns:  # a database from before phone linking
            self._db.execute(
                "ALTER TABLE runs ADD COLUMN link_id INTEGER REFERENCES links(id) "
                "ON DELETE SET NULL"
            )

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
        row = self._db.execute(
            "SELECT COUNT(*) FROM runs WHERE started_at >= ?", (_stamp(moment),)
        )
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

    # --- finding runs ---

    def run_by_code(self, code: str) -> Run | None:
        row = self._db.execute(
            "SELECT id, code, started_at, ended_at FROM runs WHERE code = ?", (code,)
        ).fetchone()
        return None if row is None else Run(**dict(row))

    def linked_runs(self, browser_hash: str) -> list[Run]:
        """The runs this browser may see, newest first."""
        rows = self._db.execute(
            "SELECT runs.id, code, started_at, ended_at FROM runs "
            "JOIN links ON links.id = runs.link_id WHERE browser_hash = ? ORDER BY runs.id DESC",
            (browser_hash,),
        )
        return [Run(**dict(row)) for row in rows]

    # --- phone linking ---

    def new_link_code(self, browser_hash: str, now: datetime | None = None) -> str:
        now = now or datetime.now(UTC)
        while True:
            code = "".join(secrets.choice(LINK_DIGITS) for _ in range(6))
            with self._db:
                self._db.execute(
                    "DELETE FROM link_codes WHERE browser_hash = ? OR expires_at <= ?",
                    (browser_hash, _now()),
                )
                added = self._db.execute(
                    "INSERT OR IGNORE INTO link_codes VALUES (?, ?, ?)",
                    (code, browser_hash, _stamp(now + CODE_LIFETIME)),
                )
            if added.rowcount:
                return code

    def pending_code(self, browser_hash: str) -> str | None:
        row = self._db.execute(
            "SELECT code FROM link_codes WHERE browser_hash = ? AND expires_at > ?",
            (browser_hash, _now()),
        ).fetchone()
        return None if row is None else str(row["code"])

    def link(self, code: str, phone_hash: str) -> bool:
        """Links the phone to the browser that was shown this code. A code works once."""
        with self._db:
            row = self._db.execute(
                "DELETE FROM link_codes WHERE code = ? AND expires_at > ? RETURNING browser_hash",
                (code, _now()),
            ).fetchone()
            if row is None:
                return False
            self._blank("phone_hash", phone_hash)
            self._db.execute(
                "INSERT INTO links (phone_hash, browser_hash, last_used_at) VALUES (?, ?, ?)",
                (phone_hash, row["browser_hash"], _now()),
            )
        return True

    def _blank(self, column: Literal["phone_hash", "browser_hash"], value: str) -> None:
        self._db.execute(f"UPDATE links SET phone_hash = NULL WHERE {column} = ?", (value,))

    def _leave_live_runs(self, column: Literal["phone_hash", "browser_hash"], value: str) -> None:
        """Unlinking takes a call still going on off the page: you must not go on being watched."""
        self._db.execute(
            "UPDATE runs SET link_id = NULL WHERE ended_at IS NULL "
            f"AND link_id IN (SELECT id FROM links WHERE {column} = ?)",
            (value,),
        )

    def unlink(self, browser_hash: str) -> None:
        with self._db:
            self._leave_live_runs("browser_hash", browser_hash)
            self._blank("browser_hash", browser_hash)

    def unlink_phone(self, phone_hash: str) -> None:
        with self._db:
            self._leave_live_runs("phone_hash", phone_hash)
            self._blank("phone_hash", phone_hash)

    def attach(self, run_id: int, phone_hash: str) -> bool:
        """Puts the run on the linked page, if this phone is linked."""
        with self._db:
            row = self._db.execute(
                "UPDATE links SET last_used_at = ? WHERE phone_hash = ? RETURNING id",
                (_now(), phone_hash),
            ).fetchone()
            if row is None:
                return False
            self._db.execute("UPDATE runs SET link_id = ? WHERE id = ?", (row["id"], run_id))
        return True

    def visible_on_a_page(self, run_id: int) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM runs JOIN links ON links.id = runs.link_id "
            "WHERE runs.id = ? AND phone_hash IS NOT NULL",
            (run_id,),
        ).fetchone()
        return row is not None

    # --- keeping 30 days ---

    def delete_old(self, before: datetime) -> None:
        """Runs started, and links last used, before this moment. Readings go with their run."""
        with self._db:
            self._db.execute("DELETE FROM runs WHERE started_at < ?", (_stamp(before),))
            self._db.execute("DELETE FROM links WHERE last_used_at < ?", (_stamp(before),))
            self._db.execute("DELETE FROM link_codes WHERE expires_at <= ?", (_now(),))
