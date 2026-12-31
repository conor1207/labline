"""Thousands of short calls with an awkward caller, against a stand-in for Twilio.

The stand-in works out for itself which words were actually played, without using the
server's own idea of what was heard. Every saved reading must have been played in full,
with its warning, and then confirmed with a yes or key 1. The timers for silence and call
length don't fire here; test_main.py covers them.
"""

import asyncio
import json
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from labline.interpreter import (
    Correct,
    InterpreterError,
    Log,
    ReadingFields,
    Request,
    Simple,
)
from labline.main import Call
from labline.session import Session
from labline.speech import capitalise, read_back, say_value
from labline.store import NewReading, Store

CALLS = 2000
# Faster than the server's generous estimate, as real speech is expected to be.
LEAD, PER_WORD = 0.2, 0.3


def estimate(text: str) -> float:
    return 0.5 + 0.4 * len(text.split())


class Words:
    """A made-up language the interpreter understands perfectly, or not at all."""

    async def interpret(self, transcript: str) -> Request:
        match transcript.removeprefix("yes, ").split():
            case ["log", *pairs]:
                readings = [
                    ReadingFields(sample=sample, quantity="mass", value=value, unit="g")
                    for sample, value in zip(pairs[::2], pairs[1::2], strict=True)
                ]
                return Log(intent="log", readings=readings)
            case ["fix", value]:
                return Correct(intent="correct", value=value)
            case ["finish" | "undo" | "repeat" | "confirm" | "unclear" as intent]:
                return Simple(intent=intent)
        raise InterpreterError("garble")


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class Message:
    def __init__(self, text: str, start: float) -> None:
        self.text = text
        self.start = start
        self.end = start + LEAD + PER_WORD * len(text.split())
        self.cut: float | None = None

    def words_played(self, moment: float) -> int:
        moment = min(moment, self.end if self.cut is None else self.cut)
        if moment >= self.end:
            return len(self.text.split())
        return max(0, int((moment - self.start - LEAD) / PER_WORD))


class Twilio:
    """Plays what the server sends, one message after another, and passes on the caller."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.to_server: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.played: list[Message] = []
        self.ended = False

    async def receive(self) -> dict[str, Any]:
        return await self.to_server.get()

    async def send_text(self, data: str) -> None:
        message = json.loads(data)
        if message["type"] == "end":
            self.ended = True
            return
        busy = max((m.end for m in self.played if m.cut is None), default=0.0)
        self.played.append(Message(message["token"], max(self.clock.now, busy)))

    def send(self, **data: object) -> None:
        self.to_server.put_nowait({"type": "websocket.receive", "text": json.dumps(data)})

    def hang_up(self) -> None:
        self.to_server.put_nowait({"type": "websocket.disconnect"})

    def stop_speaking(self) -> str:
        """The caller talks over us. Returns what had been spoken of the current message."""
        now = self.clock.now
        heard = ""
        for message in self.played:
            if message.cut is None and message.end > now:
                if message.start <= now:
                    heard = " ".join(message.text.split()[: message.words_played(now)])
                message.cut = now
        return heard


class Checked(Store):
    """Checks every save against what had been played when the caller answered."""

    def __init__(self, path: str, clock: Clock) -> None:
        super().__init__(path)
        self.clock = clock
        self.twilio = Twilio(clock)
        self.answer = ""
        self.answered_at = 0.0
        self.saves = 0

    def save_readings(self, run_id: int, readings: Sequence[NewReading]) -> None:
        assert self.answer == "1" or self.answer.startswith("yes"), self.answer
        for reading in readings:
            self._check(reading)
        self.saves += len(readings)
        super().save_readings(run_id, readings)

    def _check(self, reading: NewReading) -> None:
        about = f"sample {reading.sample}."
        latest = [m for m in self.twilio.played if about in m.text][-1]
        words = read_back(reading.sample, reading.quantity, reading.value, reading.unit)
        if reading.flag_reason:
            words = f"{words} {reading.flag_reason}"
            needed = words
        else:
            needed = capitalise(say_value(reading.value, reading.unit))
        start = latest.text.rfind(words)
        assert start >= 0, f"last read-back of {about} was not {words!r}: {latest.text!r}"
        required = len((latest.text[:start] + needed).split())
        played = latest.words_played(self.answered_at)
        assert played >= required, (
            f"saved after {played} of {required} words of {latest.text!r} on {self.answer!r}"
        )


async def settle(twilio: Twilio) -> None:
    for _ in range(12):
        await asyncio.sleep(0)


def utterance(chance: random.Random) -> str:
    sample = chance.choice("AB")
    value = chance.choice(["5", "15", "25", "50", "150"])
    other = chance.choice(["5", "15", "50"])
    return chance.choice(
        ["yes"] * 8
        + ["1"] * 3
        + [f"log {sample} {value}"] * 5
        + [f"log A {value} B {other}", f"yes, log B {value}", f"fix {value}", f"fix {value}"]
        + ["no", "garble", "repeat", "confirm", "unclear", "undo", "finish", "2", "keys"]
    )


async def one_call(store: Checked, chance: random.Random) -> None:
    clock = store.clock
    clock.now = 0.0
    twilio = store.twilio = Twilio(clock)
    call = Call(twilio, Session(store), Words(), clock, estimate, 60, "key")  # type: ignore[arg-type]
    running = asyncio.create_task(call.run())
    await settle(twilio)
    for _ in range(chance.randint(3, 14)):
        if twilio.ended:
            break
        if chance.random() < 0.15:  # a noise cuts us off, and nothing is said
            clock.now += chance.choice([0.05, 0.5, 1.5])
            noise: dict[str, object] = {
                "type": "interrupt",
                "utteranceUntilInterrupt": twilio.stop_speaking(),
            }
            twilio.send(**noise)
            await settle(twilio)
        # Sometimes answer long after, sometimes over the top of what is being said.
        clock.now += chance.choice([0.05, 0.5, 1.5, 3.0, 5.0, 8.0, 12.0])
        said = utterance(chance)
        keys = f"2{chance.choice(['5', '15', '50', '1*5'])}#" if said == "keys" else said
        for part in keys if said == "keys" or said in "12" else [said]:
            speaking = any(m.cut is None and m.end > clock.now for m in twilio.played)
            heard = twilio.stop_speaking()
            store.answer, store.answered_at = part, clock.now
            events: list[dict[str, object]] = [
                {"type": "dtmf", "digit": part}
                if part in "0123456789*#"
                else {"type": "prompt", "voicePrompt": part, "last": True}
            ]
            if speaking and chance.random() < 0.8:  # an interrupt can be late or missing
                interrupt: dict[str, object] = {
                    "type": "interrupt",
                    "utteranceUntilInterrupt": heard,
                }
                events.insert(chance.choice([0, 0, 1]), interrupt)
            for event in events:
                twilio.send(**event)
            await settle(twilio)
    twilio.hang_up()
    await running


def test_an_awkward_caller_cannot_save_an_unheard_value(tmp_path: Path) -> None:
    store = Checked(":memory:", Clock())
    chance = random.Random(2027)

    async def calls() -> None:
        for _ in range(CALLS):
            await one_call(store, chance)

    asyncio.run(calls())
    assert store.saves > 200  # otherwise the test proves little
