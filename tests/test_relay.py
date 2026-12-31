import json
import xml.etree.ElementTree as ET

import pytest

from labline.relay import (
    Interrupted,
    Prompt,
    RelayError,
    end_message,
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
    assert parse_message(message(type="interrupt", utteranceUntilInterrupt="x")) == Interrupted()
    assert parse_message(message(type="error", description="bad")) == RelayError("bad")


@pytest.mark.parametrize(
    "raw",
    [
        message(type="prompt", voicePrompt="fifteen", last=False),
        message(type="prompt", voicePrompt="  ", last=True),
        message(type="prompt", voicePrompt=5, last=True),
        message(type="prompt", last=True),
        message(type="setup", sessionId="x", **{"from": "+440000000000"}),
        message(type="dtmf", digit="1"),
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
