import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from labline.store import NewReading, Store


def reading(value: str = "15", sample: str = "A", quantity: str = "mass") -> NewReading:
    return NewReading(sample, quantity, Decimal(value), "g", None, "what I heard", "voice")


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(str(tmp_path / "test.db"))


def values(store: Store, run_id: int, include_removed: bool = False) -> list[str]:
    return [str(r.value) for r in store.readings(run_id, include_removed)]


def test_precision_survives_reopening(tmp_path: Path) -> None:
    path = str(tmp_path / "test.db")
    first = Store(path)
    run_id, _ = first.start_run()
    first.save_readings(run_id, [reading("15.20"), reading("0.0000001")])
    assert [format(r.value, "f") for r in Store(path).readings(run_id)] == ["15.20", "0.0000001"]


def test_all_fields_round_trip(store: Store) -> None:
    run_id, _ = store.start_run()
    new = NewReading("B", "mass", Decimal("5"), "kg", "too big", "five kilos", "keypad")
    store.save_readings(run_id, [new])
    saved = store.readings(run_id)[0]
    assert (saved.sample, saved.quantity, saved.unit) == ("B", "mass", "kg")
    assert saved.value == Decimal(5)
    assert (saved.flag_reason, saved.heard, saved.entry_method) == (
        "too big",
        "five kilos",
        "keypad",
    )
    assert saved.created_at.endswith("+00:00")


def test_failed_save_keeps_nothing(store: Store) -> None:
    run_id, _ = store.start_run()
    broken = NewReading("A", "mass", Decimal(1), "g", None, None, "voice")  # type: ignore[arg-type]
    with pytest.raises(sqlite3.IntegrityError):
        store.save_readings(run_id, [reading("1"), reading("2"), broken])
    assert store.readings(run_id) == []


def test_undo_marks_most_recent_active_reading(store: Store) -> None:
    run_id, _ = store.start_run()
    store.save_readings(run_id, [reading("1"), reading("2")])
    undone = store.undo_last(run_id)
    assert undone is not None and undone.value == 2
    assert values(store, run_id) == ["1"]
    assert values(store, run_id, include_removed=True) == ["1", "2"]
    assert [r.removed_at is None for r in store.readings(run_id, True)] == [True, False]
    second = store.undo_last(run_id)
    assert second is not None and second.value == 1
    assert store.undo_last(run_id) is None


def test_last_reading(store: Store) -> None:
    run_id, _ = store.start_run()
    store.save_readings(run_id, [reading("1", "A"), reading("2", "B"), reading("3", "A")])
    store.undo_last(run_id)
    last = store.last_reading(run_id, "a", "mass", "g")
    assert last is not None and last.value == 1
    latest = store.last_reading(run_id, None, None)
    assert latest is not None and latest.value == 2
    assert store.last_reading(run_id, "A", "mass", "kg") is None


def test_runs_are_separate(store: Store) -> None:
    first, _ = store.start_run()
    second, _ = store.start_run()
    store.save_readings(first, [reading("1")])
    assert store.readings(second) == []
    assert store.undo_last(second) is None
    assert store.last_reading(second, "A", "mass") is None
    assert values(store, first) == ["1"]


def test_codes_are_unique_and_keep_zeros(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    numbers = iter([93, 93, 417093])
    monkeypatch.setattr("secrets.randbelow", lambda _: next(numbers))
    assert store.start_run()[1] == "000093"
    assert store.start_run()[1] == "417093"


def test_notes(store: Store) -> None:
    run_id, _ = store.start_run()
    store.add_note(run_id, "the crucible is cracked")
    assert store.notes(run_id) == ["the crucible is cracked"]


def test_end_run_keeps_the_first_end_time(store: Store) -> None:
    run_id, _ = store.start_run()
    assert store.ended_at(run_id) is None
    store.end_run(run_id)
    ended = store.ended_at(run_id)
    store.end_run(run_id)
    assert ended is not None and store.ended_at(run_id) == ended


def test_runs_since(store: Store) -> None:
    store.start_run()
    now = datetime.now(UTC)
    assert store.runs_since(now - timedelta(hours=1)) == 1
    assert store.runs_since(now + timedelta(hours=1)) == 0


def test_link_codes_work_once_and_expire(store: Store) -> None:
    code = store.new_link_code("browser")
    assert len(code) == 6 and set(code) <= set("03456789")
    assert store.pending_code("browser") == code
    assert store.link(code, "phone")
    assert not store.link(code, "phone")
    assert store.pending_code("browser") is None
    old = store.new_link_code("browser", now=datetime.now(UTC) - timedelta(minutes=11))
    assert store.pending_code("browser") is None
    assert not store.link(old, "phone")


def test_only_runs_after_linking_are_listed(store: Store) -> None:
    before, _ = store.start_run()
    assert not store.attach(before, "phone")
    store.link(store.new_link_code("browser"), "phone")
    after, code = store.start_run()
    assert store.attach(after, "phone")
    assert [run.code for run in store.linked_runs("browser")] == [code]
    assert store.visible_on_a_page(after) and not store.visible_on_a_page(before)


def test_relinking_moves_the_phone(store: Store) -> None:
    store.link(store.new_link_code("one"), "phone")
    first, _ = store.start_run()
    store.attach(first, "phone")
    store.link(store.new_link_code("two"), "phone")
    second, code = store.start_run()
    store.attach(second, "phone")
    assert [run.code for run in store.linked_runs("two")] == [code]
    assert len(store.linked_runs("one")) == 1  # keeps its own history
    assert not store.visible_on_a_page(first)


@pytest.mark.parametrize("from_phone", [True, False])
def test_unlinking_leaves_no_hash(tmp_path: Path, from_phone: bool) -> None:
    path = str(tmp_path / "test.db")
    store = Store(path)
    store.link(store.new_link_code("browser"), "phone-hash")
    run_id, _ = store.start_run()
    store.attach(run_id, "phone-hash")
    if from_phone:
        store.unlink_phone("phone-hash")
    else:
        store.unlink("browser")
    assert "phone-hash" not in "\n".join(sqlite3.connect(path).iterdump())
    assert not store.visible_on_a_page(run_id)


def test_delete_old(store: Store) -> None:
    store.link(store.new_link_code("browser"), "phone")
    run_id, code = store.start_run()
    store.attach(run_id, "phone")
    store.save_readings(run_id, [reading()])
    store.add_note(run_id, "note")
    store.delete_old(datetime.now(UTC) - timedelta(days=30))
    assert store.run_by_code(code) is not None
    store.delete_old(datetime.now(UTC) + timedelta(seconds=1))
    assert store.run_by_code(code) is None
    assert store.readings(run_id, True) == [] and store.notes(run_id) == []
    assert store.linked_runs("browser") == []
    fresh, _ = store.start_run()
    assert not store.attach(fresh, "phone")


def test_opens_a_database_from_before_linking(tmp_path: Path) -> None:
    path = str(tmp_path / "test.db")
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE runs (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, "
        "started_at TEXT NOT NULL, ended_at TEXT);"
        "INSERT INTO runs (code, started_at) VALUES ('123456', '2026-12-31T00:00:00.000+00:00');"
    )
    old.commit()
    old.close()
    store = Store(path)
    run = store.run_by_code("123456")
    assert run is not None and run.ended_at is None
    Store(path)  # opening again is harmless


@pytest.mark.parametrize("unlink", ["browser", "phone"])
def test_unlinking_takes_the_live_run_off_the_page(tmp_path: Path, unlink: str) -> None:
    store = Store(str(tmp_path / "test.db"))
    store.link(store.new_link_code("b"), "p")
    ended, _ = store.start_run()
    store.attach(ended, "p")
    store.end_run(ended)
    live, _ = store.start_run()
    store.attach(live, "p")
    store.unlink("b") if unlink == "browser" else store.unlink_phone("p")
    assert [run.id for run in store.linked_runs("b")] == [ended]
