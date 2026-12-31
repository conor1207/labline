"""Talk to Lab Line by typing, with no phone, key or account.

Until Gemini is connected, it knows the phrases in PHRASES. To try anything else,
type a structured request as JSON, for example:
{"intent": "log", "readings": [{"sample": "A", "quantity": "mass", "value": "15", "unit": "g"}]}
"""

import argparse
import asyncio
from collections.abc import Sequence

from labline.interpreter import (
    Correct,
    FakeInterpreter,
    Log,
    ReadingFields,
    Request,
    Simple,
    parse_request,
)
from labline.session import Session, take_turn
from labline.store import Store


def _mass(value: str) -> Log:
    reading = ReadingFields(sample="A", quantity="mass", value=value, unit="grams")
    return Log(intent="log", readings=[reading])


PHRASES: dict[str, Request] = {
    "Sample A, mass, fifteen grams": _mass("15"),
    "Sample A, mass, fifty grams": _mass("50"),
    "No, fifteen point two": Correct(intent="correct", value="15.2"),
    "Scrap that last one": Simple(intent="undo"),
    "Say that again": Simple(intent="repeat"),
    "Help": Simple(intent="help"),
    "That's everything": Simple(intent="finish"),
}


class TypedInterpreter(FakeInterpreter):
    async def interpret(self, transcript: str) -> Request:
        if transcript.lstrip().startswith("{"):
            return parse_request(transcript)
        return await super().interpret(transcript)


async def _call(store: Store) -> None:
    session = Session(store)
    interpreter = TypedInterpreter(PHRASES)
    print(f"Run code: {session.code}")
    print(f"Agent:  {session.greeting()}")
    while True:
        try:
            line = input("Caller: ")
        except EOFError:
            session.hang_up()
            print("\nCaller hung up.")
            break
        reply = await take_turn(session, interpreter, line)
        print(f"Agent:  {reply.text}")
        if reply.end:
            break

    print("\nSaved log:")
    for reading in store.readings(session.run_id, include_removed=True):
        notes = [reading.flag_reason, "removed" if reading.removed_at else None]
        suffix = "".join(f"  [{note}]" for note in notes if note)
        print(f"  {reading.sample}  {reading.quantity}  {reading.value:f} {reading.unit}{suffix}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Talk to Lab Line by typing.")
    parser.add_argument("--db", default="simulate.db", help="SQLite file (default: simulate.db)")
    store = Store(parser.parse_args(argv).db)
    try:
        asyncio.run(_call(store))
    finally:
        store.close()


if __name__ == "__main__":
    main()
