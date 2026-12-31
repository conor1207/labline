import json
import xml.etree.ElementTree as ET

import pytest

from labline.relay import (
    Digit,
    Interrupted,
    Prompt,
    RelayError,
    Setup,
    busy_twiml,
    end_message,
    heard_all,
    parse_message,
    speaking_seconds,
    text_message,
    twiml,
)


def message(**data: object) -> str:
    return json.dumps(data)


def test_prompt() -> None:
    raw = message(type="prompt", voicePrompt="fifteen grams", lang="en-US", last=True)
    assert parse_message(raw) == Prompt("fifteen grams")


def test_interrupt_and_error() -> None:
    assert parse_message(message(type="interrupt", utteranceUntilInterrupt="x")) == Interrupted("x")
    assert parse_message(message(type="error", description="bad")) == RelayError("bad")


@pytest.mark.parametrize(
    "raw",
    [
        message(type="prompt", voicePrompt="fifteen", last=False),
        message(type="prompt", voicePrompt="  ", last=True),
        message(type="prompt", voicePrompt=5, last=True),
        message(type="prompt", last=True),
        message(type="something new"),
        message(voicePrompt="x"),
        "[]",
        "null",
        "not json",
        "",
    ],
)
def test_ignored(raw: str) -> None:
    assert parse_message(raw) is None


def test_outgoing() -> None:
    assert json.loads(text_message("Saved.")) == {"type": "text", "token": "Saved.", "last": True}
    assert json.loads(end_message()) == {"type": "end"}


def test_twiml() -> None:
    xml = twiml("wss://h.app/ws", 'Say "grams" & more', ["gram", "temperature"])
    root = ET.fromstring(xml)
    relay = root.find("./Connect/ConversationRelay")
    assert root.tag == "Response" and relay is not None
    assert relay.attrib == {
        "url": "wss://h.app/ws",
        "welcomeGreeting": 'Say "grams" & more',
        "language": "en-US",
        "dtmfDetection": "true",
        "hints": "gram,temperature",
    }


def test_speaking_time_grows_with_words() -> None:
    assert speaking_seconds("") > 0
    assert speaking_seconds("one two three four five") == pytest.approx(2.5)


@pytest.mark.parametrize(
    ("must_hear", "heard", "expected"),
    [
        ("Fifteen, one five, grams", "Fifteen, one five, grams. Mass,", True),
        ("Fifteen, one five, grams", "Fifteen, one five, grams", True),
        ("Fifteen, one five, grams", "Fifteen, one", False),
        ("Fifteen, one five, grams", "Fifteen, one five,", False),
        ("Five, grams", "Fifteen, one five, grams", False),
        ("Five, grams", "Twenty-five, two five, grams", False),
        ("Fifteen", "Fifteenth of May", False),
        ("Five, grams", "Mass. Five, grams", False),
        ("Fifteen, grams", "", False),
        ("", "anything", False),
    ],
)
def test_heard_all(must_hear: str, heard: str, expected: bool) -> None:
    assert heard_all(must_hear, heard) is expected


def test_dtmf_and_interrupt_text() -> None:
    assert parse_message(message(type="dtmf", digit="#")) == Digit("#")
    assert parse_message(message(type="dtmf", digit="12")) is None
    assert parse_message(message(type="dtmf")) is None
    heard = message(type="interrupt", utteranceUntilInterrupt="Fifteen")
    assert parse_message(heard) == Interrupted("Fifteen")
    assert parse_message(message(type="interrupt")) == Interrupted("")


def test_busy_twiml() -> None:
    root = ET.fromstring(busy_twiml("Please call <later>."))
    assert [child.tag for child in root] == ["Say", "Hangup"]
    assert root[0].text == "Please call <later>."


def test_setup_gives_the_caller() -> None:
    raw = message(type="setup", sessionId="x", **{"from": "+447700900123"})
    assert parse_message(raw) == Setup("+447700900123")
    assert parse_message(message(type="setup")) == Setup("")
    assert "7700900123" not in repr(parse_message(raw))
