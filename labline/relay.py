"""Twilio Conversation Relay: the TwiML, and the messages in each direction."""

import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field

from labline.interpreter import normalise


@dataclass(frozen=True)
class Prompt:
    """A finished sentence from the caller."""

    text: str


@dataclass(frozen=True)
class Setup:
    """The start of a call."""

    caller: str = field(repr=False)  # their number, so it must never be printed


@dataclass(frozen=True)
class Interrupted:
    """The caller talked over the agent."""

    heard: str = ""  # what had been spoken when they did


@dataclass(frozen=True)
class Digit:
    """A key pressed on the phone."""

    digit: str


@dataclass(frozen=True)
class RelayError:
    description: str


Message = Setup | Prompt | Interrupted | Digit | RelayError


def parse_message(raw: str) -> Message | None:
    """None means ignore it."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    match data.get("type"):
        case "setup":
            caller = data.get("from")
            return Setup(caller if isinstance(caller, str) else "")
        case "prompt":
            text = data.get("voicePrompt")
            if data.get("last") is True and isinstance(text, str) and text.strip():
                return Prompt(text)
        case "interrupt":
            heard = data.get("utteranceUntilInterrupt")
            return Interrupted(heard if isinstance(heard, str) else "")
        case "dtmf":
            digit = data.get("digit")
            if isinstance(digit, str) and len(digit) == 1:
                return Digit(digit)
        case "error":
            return RelayError(str(data.get("description", ""))[:200])
    return None


def text_message(text: str) -> str:
    return json.dumps({"type": "text", "token": text, "last": True})


def end_message() -> str:
    return json.dumps({"type": "end"})


def twiml(ws_url: str, greeting: str, hints: Sequence[str]) -> str:
    response = ET.Element("Response")
    ET.SubElement(
        ET.SubElement(response, "Connect"),
        "ConversationRelay",
        url=ws_url,
        welcomeGreeting=greeting,
        language="en-US",
        dtmfDetection="true",
        hints=",".join(hints),
    )
    return ET.tostring(response, encoding="unicode")


def heard_all(must_hear: str, heard: str) -> bool:
    """Whether what was spoken starts with everything the caller had to hear, in whole words."""
    needed = normalise(must_hear).split()
    return bool(needed) and normalise(heard).split()[: len(needed)] == needed


def busy_twiml(message: str) -> str:
    response = ET.Element("Response")
    ET.SubElement(response, "Say").text = message
    ET.SubElement(response, "Hangup")
    return ET.tostring(response, encoding="unicode")


def speaking_seconds(text: str) -> float:
    """A generous guess at how long the text takes to be spoken and heard."""
    return 0.5 + 0.4 * len(text.split())
