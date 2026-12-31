"""The state of one call, and what to say next. No network code.

A reading is saved in exactly one place, Session._save. It is reached only when our own
code recognises a yes in the caller's words, or key 1 while a reading is being confirmed.
"""

import asyncio
import logging
import re
import sqlite3
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import Enum, auto

from labline import checks, speech
from labline.interpreter import (
    Correct,
    Interpreter,
    InterpreterError,
    Log,
    Note,
    Query,
    ReadingFields,
    Request,
    is_value,
    normalise,
)
from labline.linking import spoken_link_code
from labline.store import EntryMethod, NewReading, Store

log = logging.getLogger("labline")

GREETING = (
    'Lab Line, an AI logging assistant. Tell me a reading, like "sample A, temperature, '
    'eight hundred and fifty degrees Celsius". For this demo, please use made-up data.'
)
SORRY = "Sorry, I didn't catch that. Please say it again."
WHICH_PART = "Which part was wrong?"
HELP = (
    'Tell me a sample, a quantity, a value and a unit. You can also say "undo", '
    '"note", or "that\'s everything".'
)

TYPE_IT = "Type the value, using star for the point, then hash."
NOT_A_NUMBER = "That wasn't a number. Type it again, then hash."
OFFER_KEYPAD = "You can also press 2 and type it."
_MAX_TYPED = 20  # longer than any value we accept

LINKED = "Your phone is linked. New readings will appear on your page."
BAD_CODE = "That link code didn't work. Check the page and try again."
NO_MORE_CODES = "I can't link this call. Please ring again."
HIDDEN_NUMBER = "I can't link a hidden number. You'll get a run code at the end."
UNLINKED = "This phone is no longer linked."
SHORT_CODE = "I need all six digits of the link code."
_UNLINK = {"unlink", "unlink this phone", "unlink my phone"}
_LINK_TRIES = 3

_GAP = r"[\s.,!?;:]*"
# "Correct" can start an instruction ("correct the mass to..."), so it only counts
# as a yes when a pause or the end of the sentence follows it.
_YES = re.compile(
    r"(?:(?:yes|yeah|yep|yup|that[’']?s (?:right|correct))\b|correct(?=\s*(?:[.,!?;:]|$)))" + _GAP,
    re.IGNORECASE,
)
# Harmless words after a yes. Not a yes on their own.
_AFTER_YES = re.compile(r"(?:that[’']?s it|it is|please|thanks|thank you)\b" + _GAP, re.IGNORECASE)
_LEADING_NO = re.compile(r"\W*(?:no(?!\W+problem\b)|nope|wrong|not)\b", re.IGNORECASE)
# The only way a new reading may follow a yes and let the pending one be saved.
_NEXT_SAMPLE = re.compile(
    r"\W*(?:(?:next|and|then)\W+)*sample\W+(?!(?:is|was|should|s|name|number)\b)", re.IGNORECASE
)
_NO = {"no", "nope", "wrong", "that's wrong", "no that's wrong", "that's not right"}
# What may follow a yes and still end the call. Anything else is read back again.
_DONE = {
    "that's everything", "that is everything", "that's all", "that is all", "i'm done",
    "i am done", "we're done", "done", "finished", "i'm finished", "nothing else",
    "that's everything thank you", "that's everything thanks", "that's all thanks",
}  # fmt: skip
# Words that mean the caller may be changing their mind about what they just agreed to.
_SECOND_THOUGHTS = re.compile(
    r"\b(?:but|actually|wait|hang on|hold on|sorry|no|not|except|instead|mean|meant|change)\b",
    re.IGNORECASE,
)


def split_yes(transcript: str) -> tuple[bool, str]:
    """Whether the caller led with a yes, and the words after it."""
    rest = transcript.lstrip(" \t\n.,!?;:")
    match = _YES.match(rest)
    if match is None:
        return False, transcript
    while match is not None:
        rest = rest[match.end() :]
        match = _YES.match(rest) or _AFTER_YES.match(rest)
    return True, rest


def is_plain_no(transcript: str) -> bool:
    return normalise(transcript) in _NO


class State(Enum):
    READY = auto()
    NEED_DETAIL = auto()
    CONFIRMING = auto()
    KEYPAD = auto()
    ENDED = auto()


@dataclass(frozen=True)
class Reply:
    text: str
    end: bool = False
    # The start of the text, up to the last value being read back. A yes can only answer
    # this reply once the caller has had time to hear that much. Empty if nothing is read back.
    must_hear: str = field(default="", compare=False)


def _prefixed(prefix: str, reply: Reply) -> Reply:
    must_hear = f"{prefix} {reply.must_hear}" if reply.must_hear else ""
    return replace(reply, text=f"{prefix} {reply.text}", must_hear=must_hear)


@dataclass
class _Draft:
    """A reading that is not saved yet. None means still to be asked for."""

    sample: str | None = None
    quantity: str | None = None
    value: Decimal | None = None
    unit: str | None = None
    warnings: tuple[str, ...] = ()
    heard: list[str] = field(default_factory=list)
    entry_method: EntryMethod = "voice"

    def complete(self) -> tuple[str, str, Decimal, str]:
        assert self.sample and self.quantity and self.unit and self.value is not None
        return self.sample, self.quantity, self.value, self.unit

    def read_back(self) -> str:
        return " ".join([speech.read_back(*self.complete()), *self.warnings])


def _clean_sample(text: str | None) -> str | None:
    """'sample a' -> 'A'. Longer names keep the case they were given."""
    if text is None:
        return None
    name = " ".join(re.sub(r"^\s*sample\b", "", text, flags=re.IGNORECASE).split())
    return (name.upper() if len(name) == 1 else name) or None


def _named_quantity(request: ReadingFields | Correct) -> str | None:
    """The quantity the caller named, or the one their unit belongs to."""
    if request.quantity is not None:
        return checks.resolve_quantity(request.quantity)
    unit = checks.resolve_unit(request.unit) if request.unit else None
    return checks.quantity_for_unit(unit) if unit else None


def _differs(request: ReadingFields, draft: _Draft) -> bool:
    """Whether the request names another sample or quantity than the draft has."""
    sample, quantity = _clean_sample(request.sample), _named_quantity(request)
    other_sample = sample and draft.sample and sample.lower() != draft.sample.lower()
    return bool(other_sample or (quantity and draft.quantity and quantity != draft.quantity))


def _count(n: int) -> str:
    return speech.say_number(Decimal(n))


class Session:
    def __init__(self, store: Store) -> None:
        self._store = store
        self.run_id, self.code = store.start_run()
        self.state = State.READY
        self._pending: list[_Draft] = []
        # True once the caller has said something is wrong with the pending readings.
        # A yes then repeats the read-back, because it could be answering the question.
        self._disputed = False
        # True after any other turn while confirming. A yes then answers a read-back the
        # caller may have argued with, so it is spoken again first.
        self._reread = False
        self._typed = ""
        # A hash of the caller's number, never the number. None if it is hidden.
        self._phone: str | None = None
        self._link_typed = ""
        self._bad_codes = 0
        # Times the waiting value has gone wrong. At two we offer the keypad.
        self._failures = 0
        # One turn at a time: a slow model reply must not act on a later turn's reading.
        self.lock = asyncio.Lock()
        self._last_sample: str | None = None
        self._last_quantity: str | None = None
        self._last_ready_text = GREETING

    @property
    def ended(self) -> bool:
        return self.state is State.ENDED

    def greeting(self) -> str:
        return GREETING

    def hang_up(self) -> None:
        """Saved readings stay. Pending ones are discarded."""
        self._pending = []
        self.state = State.ENDED
        try:
            self._store.end_run(self.run_id)
        except sqlite3.Error as error:  # the goodbye matters more than the end time
            log.error("Could not end the run (%s)", type(error).__name__)

    def caller_identified(self, phone: str | None) -> None:
        """Puts this run on the caller's page, if their phone is linked."""
        self._phone = phone
        if phone:
            self._store.attach(self.run_id, phone)

    def require_reread(self) -> None:
        """The next yes repeats the read-back, because it may not be answering it."""
        self._reread = True

    # --- called by take_turn ---

    def _save(self) -> bool:
        """Saves every pending reading in one transaction. False if it failed."""
        readings = []
        for draft in self._pending:
            sample, quantity, value, unit = draft.complete()
            flag = " ".join(draft.warnings) or None
            heard = " / ".join(draft.heard)
            method = draft.entry_method
            readings.append(NewReading(sample, quantity, value, unit, flag, heard, method))
        try:
            self._store.save_readings(self.run_id, readings)
        except sqlite3.Error:
            return False
        self._clear()
        return True

    def _plain_yes(self) -> Reply:
        if self._disputed or self._reread:
            return self._ask()
        if not self._save():
            return Reply("I couldn't save that. Say yes to try again.")
        return self._ready("Saved.")

    def _plain_no(self) -> Reply:
        self._disputed = True
        self._failures += 1
        return Reply(WHICH_PART)

    def _yes_and(self, request: Request, words: str, heard: str, unsettled: bool) -> Reply:
        """A yes followed by more words. Saves only if they can't be about the value."""
        if isinstance(request, Log):
            moves_on = bool(_NEXT_SAMPLE.match(words)) and all(
                reading.sample
                and all(
                    # The same value again suggests a correction, not the next reading.
                    _differs(reading, draft) and Decimal(reading.value) != draft.value
                    for draft in self._pending
                )
                for reading in request.readings
            )
        else:
            moves_on = request.intent == "finish" and normalise(words) in _DONE
        if unsettled or not moves_on or _SECOND_THOUGHTS.search(words):
            return self._replace(request, heard)
        if not self._save():
            return Reply("I couldn't save that. Say yes to try again.")
        return _prefixed("Saved.", self._apply(request, heard))

    def _replace(self, request: Request, heard: str) -> Reply:
        """Applies the request without saving, and says so if a value was replaced."""
        before = [draft.value for draft in self._pending]
        unit = self._pending[0].unit
        reply = self._apply(request, heard)
        after = [draft.value for draft in self._pending]
        old = before[0]
        replaced = isinstance(request, Log) and len(before) == 1 and after != before
        if replaced and unit and old is not None:
            dropped = speech.say_value(old, unit)
            return _prefixed(f"I haven't saved {dropped}.", reply)
        return reply

    def _apply(self, request: Request, heard: str) -> Reply:
        if isinstance(request, Log):
            return self._log(request, heard)
        if isinstance(request, Correct):
            return self._correct(request, heard)
        if isinstance(request, Note):
            self._store.add_note(self.run_id, request.text)
            return self._answer("Noted.")
        if isinstance(request, Query):
            return self._answer(self._last_saved(request))
        match request.intent:
            case "confirm":
                return self._model_confirm()
            case "reject":
                return self._reject()
            case "undo":
                return self._undo()
            case "repeat":
                return Reply(self._last_ready_text) if self.state is State.READY else self._ask()
            case "help":
                return self._answer(HELP)
            case "finish":
                return self._finish()
            case "unclear":
                return self._sorry()

    # --- one method per kind of request ---

    def _log(self, request: Log, heard: str) -> Reply:
        prefix = ""
        if self._pending:
            draft = self._open_draft()
            reading = request.readings[0]
            single = len(request.readings) == 1
            if self.state is State.CONFIRMING:
                changes_it = self._disputed or not _differs(reading, draft)
                if not (single and len(self._pending) == 1 and changes_it):
                    return self._ask("Let's finish this one first.")
                return self._change(draft, reading, heard)
            if single and not _differs(reading, draft):
                return self._change(draft, reading, heard)
            prefix = "I've dropped the unfinished one."
            self._clear()

        problems = [prefix]
        for reading in request.readings:
            named = _named_quantity(reading)
            # Carry over only what the caller left out, not a name we didn't recognise.
            carried = self._last_quantity if reading.quantity is None else None
            draft = _Draft(sample=self._last_sample, quantity=named or carried)
            problems.append(self._patch(draft, reading, heard))
            self._pending.append(draft)
            self._last_sample = draft.sample
            self._last_quantity = draft.quantity
        return self._advance(" ".join(filter(None, problems)))

    def _correct(self, request: Correct, heard: str) -> Reply:
        if not self._pending:
            return self._ready('Nothing is waiting. To remove the last reading, say "undo".')
        if not (request.sample or request.quantity or request.value or request.unit):
            return self._reject()
        if self.state is State.NEED_DETAIL or len(self._pending) == 1:
            return self._change(self._open_draft(), request, heard)

        sample = _clean_sample(request.sample)
        quantity = checks.resolve_quantity(request.quantity) if request.quantity else None
        matches = [
            draft
            for draft in self._pending
            if (sample is None or sample.lower() == (draft.sample or "").lower())
            and (request.quantity is None or quantity == draft.quantity)
        ]
        if len(matches) != 1 or not (request.value or request.unit):
            self._disputed = True
            return Reply("Which one? Tell me the sample, the quantity and the new value.")
        return self._change(matches[0], request, heard)

    def _model_confirm(self) -> Reply:
        """The model thinks the caller agreed. That is not enough to save."""
        if self.state is State.CONFIRMING and not self._disputed:
            them = "it" if len(self._pending) == 1 else "them"
            return self._ask(f"Please say yes to save {them}.")
        return self._ask()

    def _reject(self) -> Reply:
        if self.state is State.CONFIRMING:
            return self._plain_no()
        if self.state is State.NEED_DETAIL:
            return self._undo()
        return self._ready('Okay. To remove the last reading, say "undo".')

    def _undo(self) -> Reply:
        if self._pending:
            self._clear()
            return self._ready("Okay, I haven't saved that.")
        removed = self._store.undo_last(self.run_id)
        if removed is None:
            return self._ready("There's nothing to undo.")
        words = speech.read_back(removed.sample, removed.quantity, removed.value, removed.unit)
        return self._ready(f"I've removed this reading. {words}")

    def _finish(self) -> Reply:
        if self.state is State.CONFIRMING:
            one = len(self._pending) == 1
            return self._ask("That one isn't saved yet." if one else "Those aren't saved yet.")
        return self._goodbye()

    def close_now(self, reason: str) -> Reply:
        """Ends the call from our side. Anything not confirmed is dropped."""
        if self.ended:
            return Reply("", end=True)
        reply = self._goodbye()
        return replace(reply, text=f"{reason} {reply.text}")

    def _goodbye(self) -> Reply:
        prefix = "I didn't save the unfinished one. " if self._pending else ""
        readings = self._store.readings(self.run_id)
        if readings:
            flagged = sum(r.flag_reason is not None for r in readings)
            noun = "reading" if len(readings) == 1 else "readings"
            flags = _count(flagged) if flagged else "none"
            summary = f"You logged {_count(len(readings))} {noun}, with {flags} flagged."
        else:
            summary = "You didn't log any readings."
        self.hang_up()
        return Reply(f"{prefix}{summary} {self._where_to_look()}", end=True)

    def _where_to_look(self) -> str:
        try:
            if self._store.visible_on_a_page(self.run_id):
                return "Your readings are on your linked page."
        except sqlite3.Error as error:  # a run code is better than nothing
            log.error("Could not check the link (%s)", type(error).__name__)
        return (
            f"Your run code is {speech.say_code(self.code)}. "
            "Enter it on the Lab Line page to see your log."
        )

    def _last_saved(self, request: Query) -> str:
        quantity = checks.resolve_quantity(request.quantity) if request.quantity else None
        known = request.quantity is None or quantity is not None
        sample = _clean_sample(request.sample)
        last = self._store.last_reading(self.run_id, sample, quantity) if known else None
        if last is None:
            return "I don't have a saved reading for that."
        words = speech.read_back(last.sample, last.quantity, last.value, last.unit)
        return f"Your last one was: {words}"

    def _unit_letter(self, transcript: str) -> str | None:
        """"C" or "K" straight after we asked for a temperature unit is the unit, not a sample."""
        if self.state is not State.NEED_DETAIL:
            return None
        draft = self._open_draft()
        asked_for_unit = draft.sample and draft.value is not None and draft.unit is None
        letter = normalise(transcript).upper()
        if asked_for_unit and draft.quantity == "temperature" and letter in ("C", "K"):
            return letter
        return None

    # --- keypad ---

    def press(self, digit: str) -> Reply:
        """One key. An empty reply means there is nothing to say."""
        if self.state is State.KEYPAD:
            return self._type(digit)
        if self.state is State.READY:
            return self._type_link(digit)
        self._link_typed = ""
        if self.state is State.CONFIRMING and digit == "1":
            return self._plain_yes()
        if digit == "2" and self._pending:
            if len(self._pending) > 1:
                if self.state is not State.CONFIRMING:
                    return Reply("")
                self._disputed = True
                return Reply("Say which one is wrong, and its new value.")
            if self._can_type():
                self.state = State.KEYPAD
                self._typed = ""
                return Reply(TYPE_IT)
        return Reply("")

    # --- linking ---

    def _type_link(self, digit: str) -> Reply:
        """With nothing waiting, six digits and a hash are a link code."""
        if digit != "#":
            # Link codes have no 1 or 2, so those are a late "yes" or "type it": start again.
            self._link_typed = f"{self._link_typed}{digit}"[-7:] if digit in "03456789" else ""
            return Reply("")
        code, self._link_typed = self._link_typed, ""
        if not code:
            return Reply("")
        return self._ready(self._link(code) if len(code) == 6 else SHORT_CODE)

    def _link(self, code: str) -> str:
        if self._phone is None:
            return HIDDEN_NUMBER
        if self._bad_codes >= _LINK_TRIES:
            return NO_MORE_CODES
        if not self._store.link(code, self._phone):
            self._bad_codes += 1
            return BAD_CODE
        self._store.attach(self.run_id, self._phone)
        return LINKED

    def _link_request(self, transcript: str) -> Reply | None:
        """Linking and unlinking by voice. Handled here, so the model never sees a code."""
        if normalise(transcript) in _UNLINK:
            if self._phone:
                self._store.unlink_phone(self._phone)
            return self._answer(UNLINKED)
        code = spoken_link_code(transcript)
        if code is None:
            return None
        return self._answer(self._link(code) if code else SHORT_CODE)

    def _can_type(self) -> bool:
        """Whether key 2 would open the keypad: one reading, ready or missing its value."""
        if len(self._pending) != 1:
            return False
        draft = self._pending[0]
        missing_value = bool(draft.sample and draft.quantity and draft.value is None)
        return self.state is State.CONFIRMING or missing_value

    def _type(self, digit: str) -> Reply:
        if digit != "#":
            if digit in "0123456789*" and len(self._typed) <= _MAX_TYPED:
                self._typed += digit
            return Reply("")
        text = self._typed.replace("*", ".")
        self._typed = ""
        if text.startswith("."):
            text = f"0{text}"
        if not is_value(text):
            return Reply(NOT_A_NUMBER)
        draft = self._pending[0]
        draft.value = Decimal(text)
        draft.entry_method = "keypad"
        draft.heard = [f"keypad: {text}"]
        return self._advance()

    def _leave_keypad(self) -> None:
        """The caller spoke instead. Whatever was waiting has to be heard again."""
        complete = all(
            None not in (d.sample, d.quantity, d.value, d.unit) for d in self._pending
        )  # fmt: skip
        self.state = State.CONFIRMING if complete else State.NEED_DETAIL
        self._typed = ""
        self._reread = True

    def _offer(self) -> str:
        offer = self._failures >= 2 and self._can_type()
        return f" {OFFER_KEYPAD}" if offer else ""

    def _sorry(self) -> Reply:
        if self._pending:
            self._failures += 1
        return Reply(f"{SORRY}{self._offer()}")

    # --- pending readings ---

    def _clear(self) -> None:
        self._pending = []
        self._disputed = self._reread = False
        self._failures = 0
        self.state = State.READY

    def _open_draft(self) -> _Draft:
        """The first draft with something missing, or else the first draft."""
        missing = (d for d in self._pending if None in (d.sample, d.quantity, d.value, d.unit))
        return next(missing, self._pending[0])

    def _patch(self, draft: _Draft, request: ReadingFields | Correct, heard: str) -> str:
        """Copies the fields the caller gave. Returns what was wrong with them, if anything."""
        problems = []
        draft.heard.append(heard)
        if request.value is not None:
            if draft.value is not None and draft.value != Decimal(request.value):
                self._failures += 1
            draft.value = Decimal(request.value)
            draft.entry_method = "voice"
        if request.sample is not None:
            draft.sample = _clean_sample(request.sample)
        if request.quantity is not None and _named_quantity(request) is None:
            problems.append("I don't know that quantity.")
            draft.quantity = None
        else:
            draft.quantity = _named_quantity(request) or draft.quantity
        if request.unit is not None:
            draft.unit = checks.resolve_unit(request.unit)
            if draft.unit is None:
                problems.append("I don't know that unit.")
        if draft.quantity and draft.unit and (
            checks.quantity_for_unit(draft.unit) != draft.quantity
        ):  # fmt: skip
            if request.unit is not None:
                unit_name = speech.UNIT_NAMES[draft.unit][1]
                problems.append(f"{draft.quantity.capitalize()} isn't measured in {unit_name}.")
            draft.unit = None
        return " ".join(problems)

    def _change(self, draft: _Draft, request: ReadingFields | Correct, heard: str) -> Reply:
        problem = self._patch(draft, request, heard)
        self._last_sample, self._last_quantity = draft.sample, draft.quantity
        return self._advance(problem)

    def _advance(self, prefix: str = "") -> Reply:
        """Asks for the first thing missing, or checks everything and asks for a yes."""
        self._disputed = self._reread = False
        self.state = State.NEED_DETAIL
        for draft in self._pending:
            question = self._question(draft)
            if question:
                return Reply(f"{prefix} {question}".strip())
        self.state = State.CONFIRMING
        return self._ask(prefix)

    def _question(self, draft: _Draft) -> str | None:
        if draft.sample is None:
            return "Which sample is that?"
        if draft.quantity is None:
            return f"What are you measuring? {checks.say_quantities()}"
        if draft.value is None:
            return "What's the value?"
        if draft.unit is None:
            return f"What unit? {checks.say_units(draft.quantity)}"
        previous = self._store.last_reading(
            self.run_id, draft.sample, draft.quantity, draft.unit
        )  # fmt: skip
        result = checks.check(
            draft.quantity, draft.value, draft.unit, previous.value if previous else None
        )
        if result.error:
            draft.value = None
            self._failures += 1
            return f"{result.error} What's the value?{self._offer()}"
        draft.warnings = result.warnings
        return None

    # --- replies ---

    def _ready(self, text: str) -> Reply:
        self._last_ready_text = f"{text} Next?"
        return Reply(self._last_ready_text)

    def _answer(self, text: str) -> Reply:
        """Answers a side question, then returns to whatever was waiting."""
        return self._ready(text) if self.state is State.READY else self._ask(text)

    def _ask(self, prefix: str = "") -> Reply:
        """Repeats the current question. A full read-back settles any dispute."""
        if self.state is State.READY:
            return self._ready(prefix or "There's nothing waiting.")
        if self.state is State.NEED_DETAIL:
            return self._advance(prefix)
        self._disputed = self._reread = False
        words = " ".join(draft.read_back() for draft in self._pending)
        if len(self._pending) > 1:
            question = "Are those right?"
        elif self._pending[0].warnings:
            question = "Is it right?"
        else:
            question = "Is that right?"
        text = f"{prefix} {words} {question}".strip()
        *earlier, last = self._pending
        _, _, value, unit = last.complete()
        heard = [prefix, *(draft.read_back() for draft in earlier)]
        # A flagged value isn't heard until the reason for the flag is.
        value_words = speech.capitalise(speech.say_value(value, unit))
        heard.append(last.read_back() if last.warnings else value_words)
        text = f"{text}{self._offer()}"
        return Reply(text, must_hear=" ".join(filter(None, heard)))


async def take_turn(session: Session, interpreter: Interpreter, transcript: str) -> Reply:
    """One caller turn. A clear yes or no never reaches the model."""
    waited = session.lock.locked()
    async with session.lock:
        # Words spoken while we were still busy can't be answering a read-back not yet sent.
        if waited and session.state is State.CONFIRMING:
            session._reread = True
        return await _turn(session, interpreter, transcript)


async def _turn(session: Session, interpreter: Interpreter, transcript: str) -> Reply:
    if session.state is State.ENDED:
        return Reply("", end=True)
    if session.state is State.KEYPAD:
        session._leave_keypad()
    session._link_typed = ""
    linking = session._link_request(transcript)
    if linking:
        return linking

    letter = session._unit_letter(transcript)
    if letter:
        return session._apply(Correct(intent="correct", unit=letter), transcript)

    said_yes, words, unsettled = False, transcript, False
    if session.state is State.CONFIRMING:
        said_yes, words = split_yes(transcript)
        if said_yes and not words:
            return session._plain_yes()
        if is_plain_no(words):
            return session._plain_no()
        if _LEADING_NO.match(words):
            # Even if the rest is garbled, the value has been rejected.
            session._disputed = True
        # Set before the model is asked, so that a failure or an unclear reply still counts.
        unsettled = session._disputed or session._reread
        session._reread = True
    try:
        request = await interpreter.interpret(words)
    except InterpreterError:
        return session._sorry()
    if session.ended:  # the caller hung up while we were waiting
        return Reply("", end=True)
    if said_yes:
        return session._yes_and(request, words, transcript, unsettled)
    return session._apply(request, transcript)
