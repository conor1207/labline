"""Twilio Conversation Relay: the TwiML, and the messages in each direction."""

import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Prompt:
    """A finished sentence from the caller."""

    text: str


@dataclass(frozen=True)
class Interrupted:
    """The caller talked over the agent."""


@dataclass(frozen=True)
class RelayError:
    description: str


def parse_message(raw: str) -> Prompt | Interrupted | RelayError | None:
    """None means ignore it. The setup message holds the caller's number, so it is ignored."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    match data.get("type"):
        case "prompt":
            text = data.get("voicePrompt")
            if data.get("last") is True and isinstance(text, str) and text.strip():
                return Prompt(text)
        case "interrupt":
            return Interrupted()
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


def speaking_seconds(text: str) -> float:
    """A generous guess at how long the text takes to be spoken and heard."""
    return 0.5 + 0.4 * len(text.split())
