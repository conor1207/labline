import asyncio
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from labline.interpreter import (
    Correct,
    InterpreterError,
    Log,
    Note,
    Query,
    ReadingFields,
    Request,
    Simple,
)
from labline.session import Reply, Session, State, is_plain_no, split_yes, take_turn
from labline.store import Store

SORRY = "Sorry, I didn't catch that. Please say it again."
A15 = "Fifteen, one five, grams. Mass, sample A. Is that right?"


class Scripted:
    """Returns the given request, and records what it was asked."""

    def __init__(self, request: Request | None) -> None:
        self.request = request
        self.asked: list[str] = []

    async def interpret(self, transcript: str) -> Request:
        self.asked.append(transcript)
        if self.request is None:
            raise InterpreterError("bad output")
        return self.request


def say(session: Session, text: str, request: Request | None = None) -> Reply:
    return asyncio.run(take_turn(session, Scripted(request), text))


def fields(
    value: str, sample: str | None = None, quantity: str | None = None, unit: str | None = None
) -> ReadingFields:
    return ReadingFields(value=value, sample=sample, quantity=quantity, unit=unit)


def log(*readings: ReadingFields) -> Log:
    return Log(intent="log", readings=list(readings))


def correct(**changes: Any) -> Correct:
    return Correct(intent="correct", **changes)


def simple(intent: Any) -> Simple:
    return Simple(intent=intent)


MASS_15 = log(fields("15", "A", "mass", "g"))
MASS_50 = log(fields("50", "A", "mass", "g"))


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(str(tmp_path / "test.db"))


@pytest.fixture
def session(store: Store, monkeypatch: pytest.MonkeyPatch) -> Session:
    monkeypatch.setattr("secrets.randbelow", lambda _: 417093)
    return Session(store)


def saved(store: Store, session: Session) -> list[str]:
    return [f"{r.sample} {r.quantity} {r.value} {r.unit}" for r in store.readings(session.run_id)]


def test_example_call(store: Store, session: Session) -> None:
    assert session.greeting() == (
        'Lab Line, an AI logging assistant. Tell me a reading, like "sample A, temperature, '
        'eight hundred and fifty degrees Celsius". For this demo, please use made-up data.'
    )
    assert say(session, "Sample A, mass, fifteen grams.", MASS_15).text == A15
    assert say(session, "Yes.").text == "Saved. Next?"
    assert say(session, "Sample A, mass, fifty grams.", MASS_50).text == (
        "Fifty, five zero, grams. Mass, sample A. "
        "That's over three times your last reading of fifteen. Is it right?"
    )
    assert say(session, "No, fifteen point two.", correct(value="15.2")).text == (
        "Fifteen point two, one five point two, grams. Mass, sample A. Is that right?"
    )
    last = say(session, "Yes. That's everything.", simple("finish"))
    assert last == Reply(
        "Saved. You logged two readings, with none flagged. Your run code is four one seven, "
        "zero nine three. Enter it on the Lab Line page to see your log.",
        end=True,
    )
    assert session.state is State.ENDED
    assert saved(store, session) == ["A mass 15 g", "A mass 15.2 g"]
    readings = store.readings(session.run_id)
    assert [r.flag_reason for r in readings] == [None, None]
    assert readings[1].heard == "Sample A, mass, fifty grams. / No, fifteen point two."
    assert store.ended_at(session.run_id) is not None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Yes.", (True, "")),
        ("yep, that's it", (True, "")),
        ("That’s right", (True, "")),
        ("Yes, that's correct, thank you.", (True, "")),
        ("Correct.", (True, "")),
        ("Yes. That's everything.", (True, "That's everything.")),
        ("Yes, but make it sixteen", (True, "but make it sixteen")),
        ("Yes. -5 degrees", (True, "-5 degrees")),
        ("Correct the mass to sixteen", (False, "Correct the mass to sixteen")),
        ("Yesterday", (False, "Yesterday")),
        ("That's it", (False, "That's it")),
        ("Fifty", (False, "Fifty")),
        ("", (False, "")),
    ],
)
def test_split_yes(text: str, expected: tuple[bool, str]) -> None:
    assert split_yes(text) == expected


def test_is_plain_no() -> None:
    assert all(map(is_plain_no, ["No.", "nope", "That's wrong!", "No, that's wrong"]))
    assert not any(map(is_plain_no, ["No, fifteen", "Note", "yes", ""]))


@pytest.mark.parametrize(
    "request_",
    [
        simple("confirm"),
        simple("reject"),
        simple("repeat"),
        simple("help"),
        simple("finish"),
        simple("unclear"),
        simple("undo"),
        correct(value="16"),
        correct(),
        Query(intent="query"),
        Note(intent="note", text="hello"),
        MASS_50,
        log(fields("9", "B", "mass", "g")),
        None,
    ],
)
def test_nothing_saved_without_yes(
    store: Store, session: Session, request_: Request | None
) -> None:
    say(session, "Sample A, mass, fifteen grams", MASS_15)
    say(session, "mumble", request_)
    assert store.readings(session.run_id) == []


def test_model_confirm_asks_for_a_yes(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    assert say(session, "I guess so", simple("confirm")).text == f"Please say yes to save it. {A15}"
    say(session, "yes")
    assert saved(store, session) == ["A mass 15 g"]


def test_yes_with_condition_does_not_save(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "Yes, but make it sixteen", correct(value="16"))
    assert reply.text.startswith("Sixteen, one six, grams.")
    assert store.readings(session.run_id) == []


def test_yes_then_no_does_not_save(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    assert say(session, "Yes. No.").text == "Which part was wrong?"
    assert store.readings(session.run_id) == []


def test_yes_then_new_reading(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "Yes. Sample B, twenty grams", log(fields("20", "B", None, "g")))
    assert reply.text == "Saved. Twenty, two zero, grams. Mass, sample B. Is that right?"
    assert saved(store, session) == ["A mass 15 g"]


def test_yes_then_value_without_sample_is_a_correction(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "Yes, fifty grams", log(fields("50", unit="g")))
    assert "Fifty, five zero, grams. Mass, sample A." in reply.text
    assert store.readings(session.run_id) == []


def test_yes_after_no_repeats_the_read_back(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    assert say(session, "No").text == "Which part was wrong?"
    assert say(session, "Yes").text == A15
    assert store.readings(session.run_id) == []
    say(session, "Yes")
    assert saved(store, session) == ["A mass 15 g"]


def test_yes_and_finish_after_no_does_not_save(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "No")
    reply = say(session, "Yes, that's everything", simple("finish"))
    assert reply == Reply(f"That one isn't saved yet. {A15}")
    assert store.readings(session.run_id) == []


def test_after_no_a_different_sample_is_a_correction(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "No")
    reply = say(session, "Sample B, fifteen grams", log(fields("15", "B", None, "g")))
    assert reply.text == "Fifteen, one five, grams. Mass, sample B. Is that right?"


def test_correction_needs_fresh_yes(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "No, 15.2", correct(value="15.2"))
    assert store.readings(session.run_id) == []
    say(session, "yes")
    assert saved(store, session) == ["A mass 15.2 g"]


def test_jump_is_flagged_when_confirmed(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    say(session, "x", MASS_50)
    say(session, "yes")
    assert store.readings(session.run_id)[1].flag_reason == (
        "That's over three times your last reading of fifteen."
    )
    assert "with one flagged" in say(session, "done", simple("finish")).text


@pytest.mark.parametrize(
    ("reading", "question", "answer"),
    [
        (fields("15", None, "mass", "g"), "Which sample is that?", correct(sample="sample a")),
        (
            fields("15", "A", None, None),
            "What are you measuring? I can log temperature, mass, pressure, resistance, "
            "time or length.",
            correct(quantity="mass", unit="grams"),
        ),
        (
            fields("15", "A", "mass", None),
            "What unit? I can log mass in milligrams, grams or kilograms.",
            correct(unit="grams"),
        ),
        (
            fields("15", "A", "mass", "furlongs"),
            "I don't know that unit. What unit? I can log mass in milligrams, grams or kilograms.",
            correct(unit="grams"),
        ),
        (
            fields("15", "A", "mass", "bar"),
            "Mass isn't measured in bar. What unit? "
            "I can log mass in milligrams, grams or kilograms.",
            correct(unit="grams"),
        ),
        (
            fields("15", "A", "charisma", "g"),
            "I don't know that quantity. What are you measuring? I can log temperature, mass, "
            "pressure, resistance, time or length.",
            correct(quantity="mass"),
        ),
    ],
)
def test_missing_detail_is_asked_for(
    session: Session, reading: ReadingFields, question: str, answer: Correct
) -> None:
    assert say(session, "x", log(reading)).text == question
    assert session.state is State.NEED_DETAIL
    assert say(session, "answer", answer).text == A15


def test_impossible_value_is_refused(store: Store, session: Session) -> None:
    reply = say(session, "x", log(fields("-300", "A", "temperature", "°C")))
    assert reply.text == "Temperature can't be below absolute zero. What's the value?"
    say(session, "yes", simple("confirm"))
    assert store.readings(session.run_id) == []
    reply = say(session, "minus thirty", correct(value="-30"))
    assert reply.text == (
        "Minus thirty, minus three zero, degrees Celsius. Temperature, sample A. Is that right?"
    )


def test_undo_while_confirming_drops_only_pending(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    say(session, "x", MASS_50)
    assert say(session, "scrap that", simple("undo")).text == "Okay, I haven't saved that. Next?"
    assert session.state is State.READY
    assert saved(store, session) == ["A mass 15 g"]


def test_undo_when_ready(store: Store, session: Session) -> None:
    assert say(session, "undo", simple("undo")).text == "There's nothing to undo. Next?"
    say(session, "x", MASS_15)
    say(session, "yes")
    assert say(session, "undo", simple("undo")).text == (
        "I've removed this reading. Fifteen, one five, grams. Mass, sample A. Next?"
    )
    assert saved(store, session) == []


def test_finish_while_confirming(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "That's everything", simple("finish"))
    assert reply == Reply(f"That one isn't saved yet. {A15}")
    assert session.state is State.CONFIRMING


def test_finish_with_incomplete_reading(store: Store, session: Session) -> None:
    say(session, "x", log(fields("15", "A", "mass")))
    reply = say(session, "That's everything", simple("finish"))
    assert reply.end
    assert reply.text.startswith("I didn't save the unfinished one. You didn't log any readings.")


def test_note_and_query_while_confirming(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    note = say(session, "note", Note(intent="note", text="the crucible is cracked"))
    assert note.text == f"Noted. {A15}"
    assert store.notes(session.run_id) == ["the crucible is cracked"]
    query = say(session, "last?", Query(intent="query", sample="A", quantity="mass"))
    assert query.text == f"I don't have a saved reading for that. {A15}"


def test_query_when_ready(session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    query = Query(intent="query", sample="sample a", quantity="mass")
    assert say(session, "last?", query).text == (
        "Your last one was: Fifteen, one five, grams. Mass, sample A. Next?"
    )


@pytest.mark.parametrize("request_", [None, simple("unclear")])
def test_failure_changes_nothing(store: Store, session: Session, request_: Request | None) -> None:
    assert say(session, "x", request_).text == SORRY
    say(session, "x", MASS_15)
    assert say(session, "x", request_).text == SORRY
    assert say(session, "yes").text == A15  # heard again before it can be saved
    say(session, "yes")
    assert saved(store, session) == ["A mass 15 g"]


def test_repeat(session: Session) -> None:
    say(session, "x", MASS_15)
    assert say(session, "again", simple("repeat")).text == A15
    say(session, "yes")
    assert say(session, "again", simple("repeat")).text == "Saved. Next?"


def test_hang_up_discards_pending(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    say(session, "x", MASS_50)
    session.hang_up()
    assert say(session, "yes").end
    assert saved(store, session) == ["A mass 15 g"]
    assert store.ended_at(session.run_id) is not None


THREE = log(
    fields("15", "A", "mass", "g"), fields("16", "B", None, "g"), fields("17", "C", None, "g")
)


def test_three_readings_one_yes(store: Store, session: Session) -> None:
    assert say(session, "x", THREE).text == (
        "Fifteen, one five, grams. Mass, sample A. Sixteen, one six, grams. Mass, sample B. "
        "Seventeen, one seven, grams. Mass, sample C. Are those right?"
    )
    say(session, "yes")
    assert saved(store, session) == ["A mass 15 g", "B mass 16 g", "C mass 17 g"]


def test_correct_one_of_several(store: Store, session: Session) -> None:
    say(session, "x", THREE)
    vague = say(session, "No, eighteen", correct(value="18"))
    assert vague.text == "Which one? Tell me the sample, the quantity and the new value."
    say(session, "yes")
    assert store.readings(session.run_id) == []
    say(session, "B is eighteen", correct(sample="b", value="18"))
    say(session, "yes")
    assert saved(store, session) == ["A mass 15 g", "B mass 18 g", "C mass 17 g"]


def test_carry_over(session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    reply = say(session, "sixteen grams", log(fields("16", unit="g")))
    assert reply.text == "Sixteen, one six, grams. Mass, sample A. Is that right?"


def test_unit_decides_quantity(session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    reply = say(session, "x", log(fields("2", "B", None, "bar")))
    assert reply.text == "Two, bar. Pressure, sample B. Is that right?"


def test_changing_quantity_asks_for_a_new_unit(session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "No, it's a time", correct(quantity="time"))
    assert reply.text == "What unit? I can log time in seconds, minutes or hours."


def test_new_reading_does_not_replace_a_waiting_one(session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "Sample B, nine grams", log(fields("9", "B", None, "g")))
    assert reply.text == f"Let's finish this one first. {A15}"


def test_new_reading_while_detail_is_missing(session: Session) -> None:
    say(session, "x", log(fields("15", "A", "mass")))
    reply = say(session, "x", log(fields("9", "B", "mass", "g")))
    assert reply.text == (
        "I've dropped the unfinished one. Nine, grams. Mass, sample B. Is that right?"
    )


def test_two_sessions_do_not_mix(store: Store) -> None:
    first, second = Session(store), Session(store)
    say(first, "x", MASS_15)
    say(second, "x", log(fields("50", "A", "mass", "g")))
    say(first, "yes")
    second_reply = say(second, "again", simple("repeat"))
    assert "three times" not in second_reply.text
    say(second, "yes")
    assert saved(store, first) == ["A mass 15 g"]
    assert saved(store, second) == ["A mass 50 g"]
    assert store.readings(second.run_id)[0].flag_reason is None


def test_database_error_is_reported_not_claimed_as_saved(
    store: Store, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    say(session, "x", MASS_15)

    def fail(*_: object) -> None:
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(store, "save_readings", fail)
        assert say(session, "yes").text == "I couldn't save that. Say yes to try again."
    say(session, "yes")
    assert store.readings(session.run_id)[0].value == Decimal(15)


@pytest.mark.parametrize("request_", [None, simple("unclear"), simple("confirm")])
def test_yes_after_a_garbled_no_does_not_save(
    store: Store, session: Session, request_: Request | None
) -> None:
    say(session, "x", MASS_15)
    say(session, "No, mumble mumble", request_)
    # The caller rejected the value, so they must hear it again before a yes counts.
    if request_ != simple("confirm"):
        assert say(session, "yes").text == A15
    assert store.readings(session.run_id) == []
    say(session, "yes")
    assert saved(store, session) == ["A mass 15 g"]


FIFTY_A = log(fields("50", "A", "mass", "g"))


@pytest.mark.parametrize(
    ("text", "request_"),
    [
        ("Yeah, sample A, mass, fifty grams", FIFTY_A),
        ("Correct: sample A mass is fifty grams", FIFTY_A),
        ("Yes, but it's fifty. That's everything", simple("finish")),
        ("Yes, sample A, mass, fifteen grams", MASS_15),
        ("Yes, wait, sample B, fifteen grams", log(fields("15", "B", "mass", "g"))),
        ("Yes, hang on a second", simple("finish")),
    ],
)
def test_yes_followed_by_more_about_the_value_does_not_save(
    store: Store, session: Session, text: str, request_: Request
) -> None:
    say(session, "x", MASS_15)
    say(session, text, request_)
    assert store.readings(session.run_id) == []
    assert session.state is not State.ENDED


def test_replaced_reading_is_named(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "Yes, sample A, mass, fifty grams", FIFTY_A)
    assert reply.text.startswith("I haven't saved fifteen, one five, grams. Fifty, five zero")


@pytest.mark.parametrize(
    "text", ["Actually it's fifty", "That's not right, it's fifty", "Yes, wait, it's fifty"]
)
@pytest.mark.parametrize("request_", [None, simple("unclear"), simple("confirm")])
def test_unparsed_objection_is_not_forgotten(
    store: Store, session: Session, text: str, request_: Request | None
) -> None:
    say(session, "x", MASS_15)
    reply = say(session, text, request_)
    if A15 not in reply.text:
        assert say(session, "yes").text == A15
    assert store.readings(session.run_id) == []


def test_turns_do_not_overlap(store: Store, session: Session) -> None:
    class Slow(Scripted):
        async def interpret(self, transcript: str) -> Request:
            await asyncio.sleep(0.02)
            return await super().interpret(transcript)

    async def both() -> None:
        await asyncio.gather(
            take_turn(session, Slow(simple("finish")), "Yes. That's everything"),
            take_turn(session, Scripted(correct(value="50")), "No, fifty"),
        )

    say(session, "x", MASS_15)
    asyncio.run(both())
    assert saved(store, session) == ["A mass 15 g"]


def test_hang_up_during_a_turn_saves_nothing(store: Store, session: Session) -> None:
    class HangsUp(Scripted):
        async def interpret(self, transcript: str) -> Request:
            session.hang_up()
            return await super().interpret(transcript)

    reply = asyncio.run(take_turn(session, HangsUp(MASS_15), "fifteen grams"))
    assert reply.end
    assert store.readings(session.run_id) == []


@pytest.mark.parametrize(
    "text",
    [
        "Yeah, nope, sample B, fifteen grams",
        "Yeah, wrong, sample B, fifteen grams",
        "Yeah, that isn't A, it's sample B, fifteen grams",
        "Yeah, make that sample B, fifteen grams",
        "Yes, sample B I mean, fifteen grams",
        "Yes, sample is B, fifteen grams",
        "Yes, sample should be B, fifteen grams",
        "Yes, sample was B, fifteen grams",
        "Yes, and sample's B, fifteen grams",
        "Yes, sample B rather, fifteen grams",
        "Yes, sample B, isn't it, fifteen grams",
        "Yes, sample B",
    ],
)
def test_yes_then_sample_correction_does_not_save(
    store: Store, session: Session, text: str
) -> None:
    say(session, "x", MASS_15)
    say(session, text, log(fields("15", "B", "mass", "g")))
    assert store.readings(session.run_id) == []


@pytest.mark.parametrize("text", ["Yes. Next, sample B, twenty grams", "Yes, and sample B, 20 g"])
def test_yes_then_next_sample_still_saves(store: Store, session: Session, text: str) -> None:
    say(session, "x", MASS_15)
    say(session, text, log(fields("20", "B", None, "g")))
    assert saved(store, session) == ["A mass 15 g"]


def test_no_with_a_new_sample_changes_the_sample(session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "No, sample B, fifteen grams", log(fields("15", "B", None, "g")))
    assert reply.text == "Fifteen, one five, grams. Mass, sample B. Is that right?"


@pytest.mark.parametrize(
    ("first", "slow_text", "slow_request"),
    [
        (MASS_15, "Actually fifty", correct(value="50")),
        (None, "sample A, mass, fifty grams", FIFTY_A),
    ],
)
def test_yes_spoken_before_the_read_back_does_not_save(
    store: Store, session: Session, first: Request | None, slow_text: str, slow_request: Request
) -> None:
    class Slow(Scripted):
        async def interpret(self, transcript: str) -> Request:
            await asyncio.sleep(0.02)
            return await super().interpret(transcript)

    async def both() -> Reply:
        _, second = await asyncio.gather(
            take_turn(session, Slow(slow_request), slow_text),
            take_turn(session, Scripted(None), "Yes"),
        )
        return second

    if first:
        say(session, "x", first)
    reply = asyncio.run(both())
    assert reply.text.startswith("Fifty, five zero, grams.")
    assert store.readings(session.run_id) == []


def test_yes_sample_is_b_with_a_new_value_does_not_save(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "Yes, sample is B, fifty grams", log(fields("50", "B", "mass", "g")))
    assert store.readings(session.run_id) == []


def test_no_problem_is_not_a_rejection(session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "No problem, sample B, twenty grams", log(fields("20", "B", None, "g")))
    assert reply.text == f"Let's finish this one first. {A15}"


def test_require_reread(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    session.require_reread()
    assert say(session, "yes").text == A15
    assert store.readings(session.run_id) == []


@pytest.mark.parametrize(
    ("request_", "up_to"),
    [
        (MASS_15, "Fifteen, one five, grams"),
        (THREE, "Seventeen, one seven, grams"),
    ],
)
def test_reply_says_what_must_be_heard(session: Session, request_: Request, up_to: str) -> None:
    reply = say(session, "x", request_)
    assert reply.must_hear.endswith(up_to)
    assert reply.text.startswith(reply.must_hear)


def test_must_hear_survives_a_prefix(session: Session) -> None:
    say(session, "x", MASS_15)
    reply = say(session, "Yes. Sample B, twenty grams", log(fields("20", "B", None, "g")))
    assert reply.must_hear == "Saved. Twenty, two zero, grams"


def test_no_read_back_means_nothing_to_hear(session: Session) -> None:
    say(session, "x", MASS_15)
    assert say(session, "yes").must_hear == ""


@pytest.mark.parametrize(("spoken", "unit_name"), [("C.", "degrees Celsius"), ("k", "kelvin")])
def test_lone_letter_answers_the_unit_question(
    session: Session, spoken: str, unit_name: str
) -> None:
    say(session, "x", log(fields("80", "A", "temperature", None)))
    reply = say(session, spoken)  # no model request: our code must handle it
    assert reply.text.endswith(f"{unit_name}. Temperature, sample A. Is that right?")


def test_lone_letter_elsewhere_is_left_to_the_model(session: Session) -> None:
    say(session, "x", log(fields("80", None, "temperature", "°C")))
    reply = say(session, "C", correct(sample="C"))
    assert "sample C" in reply.text


def press(session: Session, keys: str) -> Reply:
    reply = Reply("")
    for key in keys:
        reply = session.press(key)
    return reply


OFFER = "You can also press 2 and type it."
TYPE = "Type the value, using star for the point, then hash."


def test_key_1_is_yes(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    assert press(session, "1").text == "Saved. Next?"
    assert saved(store, session) == ["A mass 15 g"]


def test_typed_value_is_read_back_then_saved(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    assert press(session, "2").text == TYPE
    assert session.state is State.KEYPAD
    assert press(session, "15*2").text == ""
    reply = press(session, "#")
    assert reply.text == (
        "Fifteen point two, one five point two, grams. Mass, sample A. Is that right?"
    )
    assert store.readings(session.run_id) == []
    say(session, "yes")
    reading = store.readings(session.run_id)[0]
    assert (str(reading.value), reading.entry_method, reading.heard) == (
        "15.2",
        "keypad",
        "keypad: 15.2",
    )


@pytest.mark.parametrize(
    ("keys", "words"), [("0*05", "Zero point zero five"), ("*5", "Zero point five")]
)
def test_typed_decimals(session: Session, keys: str, words: str) -> None:
    say(session, "x", MASS_15)
    assert press(session, f"2{keys}#").text.startswith(words)


@pytest.mark.parametrize("keys", ["", "1*2*3", "12345678901", "5*", "1" * 40])
def test_bad_entry_asks_again(store: Store, session: Session, keys: str) -> None:
    say(session, "x", MASS_15)
    reply = press(session, f"2{keys}#")
    assert reply.text == "That wasn't a number. Type it again, then hash."
    assert session.state is State.KEYPAD
    assert press(session, "7#").text.startswith("Seven,")
    assert store.readings(session.run_id) == []


def test_keys_do_nothing_when_nothing_is_waiting(store: Store, session: Session) -> None:
    for key in "12#*5":
        assert session.press(key).text == ""
    assert session.state is State.READY


def test_speaking_leaves_the_keypad(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    press(session, "25")
    assert say(session, "yes").text == A15
    assert session.state is State.CONFIRMING
    assert store.readings(session.run_id) == []


def test_spoken_correction_after_typing_counts_as_voice(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    press(session, "216#")
    say(session, "x", correct(value="17"))
    say(session, "yes")
    assert store.readings(session.run_id)[0].entry_method == "voice"


def test_keypad_for_a_refused_value(store: Store, session: Session) -> None:
    say(session, "x", log(fields("-300", "A", "temperature", "°C")))
    assert press(session, "2").text == TYPE
    assert press(session, "80#").text.startswith("Eighty, eight zero, degrees Celsius.")
    say(session, "yes")
    assert saved(store, session) == ["A temperature 80 °C"]


def test_speaking_leaves_the_keypad_for_a_refused_value(store: Store, session: Session) -> None:
    say(session, "x", log(fields("-300", "A", "temperature", "°C")))
    press(session, "2")
    assert say(session, "um").text == f"{SORRY} {OFFER}"
    assert session.state is State.NEED_DETAIL
    assert store.readings(session.run_id) == []


def test_keypad_is_for_one_reading_only(session: Session) -> None:
    say(session, "x", THREE)
    assert press(session, "2").text == "Say which one is wrong, and its new value."
    assert session.state is State.CONFIRMING


@pytest.mark.parametrize(
    "turns",
    [
        [("No", None), ("x", correct(value="16"))],
        [("x", correct(value="16")), ("x", correct(value="17"))],
        [("mumble", None), ("mumble", None)],
    ],
)
def test_keypad_is_offered_after_two_failures(
    session: Session, turns: list[tuple[str, Request | None]]
) -> None:
    say(session, "x", MASS_15)
    first = say(session, *turns[0])
    assert OFFER not in first.text
    assert say(session, *turns[1]).text.endswith(OFFER)


def test_failures_reset_for_the_next_reading(session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "mumble", None)
    say(session, "mumble", None)
    say(session, "yes")
    say(session, "yes")
    assert OFFER not in say(session, "x", MASS_15).text


def test_a_warning_must_be_heard(session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    reply = say(session, "x", MASS_50)
    assert reply.must_hear.endswith("your last reading of fifteen.")


def test_close_now(store: Store, session: Session) -> None:
    say(session, "x", MASS_15)
    say(session, "yes")
    say(session, "x", MASS_50)
    reply = session.close_now("I'll end the call now.")
    assert reply.end
    assert reply.text.startswith(
        "I'll end the call now. I didn't save the unfinished one. "
        "You logged one reading, with none flagged. Your run code is four one seven"
    )
    assert saved(store, session) == ["A mass 15 g"]
    assert session.ended and store.ended_at(session.run_id) is not None
    assert session.close_now("x") == Reply("", end=True)


def test_keypad_is_not_offered_when_key_2_would_do_nothing(session: Session) -> None:
    say(session, "x", log(fields("15", "A", "mass", None)))
    say(session, "mumble", None)
    assert OFFER not in say(session, "mumble", None).text
    assert press(session, "2").text == ""
