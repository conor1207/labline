"""Talk to Lab Line by typing, with no phone, key or account.

With --gemini it understands ordinary sentences, using the key in .env. Without it,
it knows only the phrases in PHRASES.
Either way you can also type a structured request as JSON, for example:
{"intent": "log", "readings": [{"sample": "A", "quantity": "mass", "value": "15", "unit": "g"}]}
"""

import argparse
import asyncio
from collections.abc import Sequence

from labline import gemini
from labline.config import ConfigError, load_settings
from labline.interpreter import (
    Correct,
    FakeInterpreter,
    Interpreter,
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


class TypedInterpreter:
    """Lets a line of JSON stand in for what the other interpreter would have returned."""

    def __init__(self, spoken: Interpreter) -> None:
        self._spoken = spoken

    async def interpret(self, transcript: str) -> Request:
        if transcript.lstrip().startswith("{"):
            return parse_request(transcript)
        return await self._spoken.interpret(transcript)


def _interpreter(use_gemini: bool) -> TypedInterpreter:
    if not use_gemini:
        return TypedInterpreter(FakeInterpreter(PHRASES))
    try:
        settings = load_settings()
    except ConfigError as error:
        raise SystemExit(str(error)) from None
    generate = gemini.gemini_generate(settings.gemini_api_key, settings.gemini_model)
    return TypedInterpreter(gemini.GeminiInterpreter(generate))


async def _call(store: Store, interpreter: Interpreter) -> None:
    session = Session(store)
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
    parser.add_argument("--gemini", action="store_true", help="understand sentences with Gemini")
    args = parser.parse_args(argv)
    interpreter = _interpreter(args.gemini)
    store = Store(args.db)
    try:
        asyncio.run(_call(store, interpreter))
    finally:
        store.close()


if __name__ == "__main__":
    main()
