import asyncio
import logging
from pathlib import Path

import pytest

from labline.interpreter import Log, ReadingFields, Request, Simple
from labline.linking import phone_hash, spoken_link_code
from labline.session import Reply, Session, State, take_turn
from labline.store import Store

A15 = "Fifteen, one five, grams. Mass, sample A. Is that right?"


def test_phone_hash() -> None:
    first = phone_hash("+447700900123", "key")
    assert first is not None and "7700900123" not in first and len(first) == 64
    assert phone_hash("+447700900123", "key") == first
    assert phone_hash("+447700900123", "other") != first


@pytest.mark.parametrize(
    "number",
    ["anonymous", "", "07700900123", "+266696687", "+7378742833", "+2562533", "+8656696",
     "+86282452253", "client:alice", "+12"],
)  # fmt: skip
def test_hidden_numbers_are_never_hashed(number: str) -> None:
    assert phone_hash(number, "key") is None


@pytest.mark.parametrize(
    ("transcript", "code"),
    [
        ("link four three seven zero nine three", "437093"),
        ("Link 437093.", "437093"),
        ("link my phone, code 437 093", "437093"),
        ("Link code four, three, seven, oh, nine, three", "437093"),
        ("link four three seven", ""),
        ("link 4370933", ""),
        ("link", None),
        ("link the two samples", None),
        ("four three seven zero nine three", None),
    ],
)
def test_spoken_link_code(transcript: str, code: str | None) -> None:
    assert spoken_link_code(transcript) == code


class NoModel:
    async def interpret(self, transcript: str) -> Request:
        raise AssertionError(f"the model was asked about {transcript!r}")


class Fixed:
    def __init__(self, request: Request) -> None:
        self.request = request

    async def interpret(self, transcript: str) -> Request:
        return self.request


MASS_15 = Log(
    intent="log", readings=[ReadingFields(sample="A", quantity="mass", value="15", unit="g")]
)


def say(session: Session, text: str, request: Request | None = None) -> Reply:
    return asyncio.run(take_turn(session, Fixed(request) if request else NoModel(), text))


def press(session: Session, keys: str) -> Reply:
    reply = Reply("")
    for key in keys:
        reply = session.press(key)
    return reply


def done(session: Session) -> str:
    return say(session, "done", Simple(intent="finish")).text


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(str(tmp_path / "test.db"))


def caller(store: Store, phone: str | None = "phone") -> Session:
    session = Session(store)
    session.caller_identified(phone)
    return session


LINKED = "Your phone is linked. New readings will appear on your page."
BAD = "That link code didn't work. Check the page and try again."


def test_typed_link(store: Store) -> None:
    code = store.new_link_code("browser")
    session = caller(store)
    say(session, "x", MASS_15)
    say(session, "yes")
    assert press(session, f"{code}#").text == f"{LINKED} Next?"
    assert [run.code for run in store.linked_runs("browser")] == [session.code]
    goodbye = done(session)
    assert "Your readings are on your linked page." in goodbye and "run code" not in goodbye


def test_spoken_link(store: Store, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    code = store.new_link_code("browser")
    session = caller(store)
    assert say(session, f"link {code}").text == f"{LINKED} Next?"
    assert code not in caplog.text


def test_next_call_is_already_linked(store: Store) -> None:
    store.link(store.new_link_code("browser"), "phone")
    session = caller(store)
    assert [run.code for run in store.linked_runs("browser")] == [session.code]
    assert "run code" not in done(session)


def test_unlinked_caller_still_gets_a_code(store: Store) -> None:
    assert "Your run code is" in done(caller(store))
    assert "Your run code is" in done(caller(store, None))


def test_link_code_while_a_value_waits_saves_and_links_nothing(store: Store) -> None:
    for _ in range(200):
        code = store.new_link_code("browser")
        session = caller(store)
        say(session, "x", MASS_15)
        press(session, f"{code}#")
        assert session.state is State.CONFIRMING
        assert store.readings(session.run_id) == []
    assert store.linked_runs("browser") == []


def test_spoken_link_while_a_value_waits(store: Store) -> None:
    code = store.new_link_code("browser")
    session = caller(store)
    say(session, "x", MASS_15)
    assert say(session, f"link {code}").text == f"{LINKED} {A15}"
    assert store.readings(session.run_id) == []


def test_three_wrong_codes(store: Store) -> None:
    session = caller(store)
    for _ in range(3):
        assert press(session, "333333#").text == f"{BAD} Next?"
    code = store.new_link_code("browser")
    assert press(session, f"{code}#").text == "I can't link this call. Please ring again. Next?"
    assert store.linked_runs("browser") == []


def test_short_spoken_code(store: Store) -> None:
    reply = say(caller(store), "link four three")
    assert reply.text == "I need all six digits of the link code. Next?"


def test_hidden_number_cannot_link(store: Store) -> None:
    code = store.new_link_code("browser")
    session = caller(store, None)
    assert press(session, f"{code}#").text == (
        "I can't link a hidden number. You'll get a run code at the end. Next?"
    )


@pytest.mark.parametrize("by_phone", [True, False])
def test_unlinking_during_a_call_brings_the_code_back(store: Store, by_phone: bool) -> None:
    store.link(store.new_link_code("browser"), "phone")
    session = caller(store)
    if by_phone:
        assert say(session, "Unlink this phone.").text == "This phone is no longer linked. Next?"
    else:
        store.unlink("browser")
    assert "Your run code is" in done(session)


@pytest.mark.parametrize(
    "said",
    [
        "Okay, link 437093",
        "Please link 437093",
        "Yes, link 437093",
        "hi link 437093 thank you",
        "link to 437093",
        "Link code: 437093 please",
    ],
)
def test_politely_said_codes(said: str) -> None:
    assert spoken_link_code(said) == "437093"


@pytest.mark.parametrize("said", ["link four thirty seven oh nine three", "link double four 7093"])
def test_codes_that_cannot_be_read_never_reach_the_model(said: str) -> None:
    assert spoken_link_code(said) == ""


@pytest.mark.parametrize("said", ["link the two samples", "okay fifteen grams", "yes"])
def test_other_speech_is_not_a_link_code(said: str) -> None:
    assert spoken_link_code(said) is None


@pytest.mark.parametrize("keys", ["43709#", "4370933#"])
def test_a_typed_code_of_the_wrong_length_is_answered(tmp_path: Path, keys: str) -> None:
    session = caller(Store(str(tmp_path / "test.db")))
    assert press(session, keys).text == "I need all six digits of the link code. Next?"


@pytest.mark.parametrize("stray", ["1", "2", "11"])
def test_a_stray_yes_key_does_not_spoil_a_code(tmp_path: Path, stray: str) -> None:
    store = Store(str(tmp_path / "test.db"))
    session = caller(store)
    assert press(session, stray + store.new_link_code("b") + "#").text == f"{LINKED} Next?"


@pytest.mark.parametrize("said", ["link 437093 um", "link 437093 is my code"])
def test_a_code_with_words_after_it_never_reaches_the_model(said: str) -> None:
    assert spoken_link_code(said) == ""
