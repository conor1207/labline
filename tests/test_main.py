import asyncio
import logging
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from labline.config import ServerSettings
from labline.interpreter import InterpreterError, Log, ReadingFields, Request, Simple
from labline.main import create_app, main
from labline.relay import speaking_seconds
from labline.store import Store

TOKEN = "secret-token"
WS = "wss://h.app/ws"
A15 = "Fifteen, one five, grams. Mass, sample A. Is that right?"
SORRY = "Sorry, I didn't catch that. Please say it again."


def reading(value: str) -> Log:
    fields = ReadingFields(sample="A", quantity="mass", value=value, unit="g")
    return Log(intent="log", readings=[fields])


class Phone:
    """Stands in for Gemini. "slow" takes a while; "crash" raises."""

    async def interpret(self, transcript: str) -> Request:
        if transcript.startswith("slow"):
            await asyncio.sleep(0.3)
        if transcript == "crash":
            raise RuntimeError("secret words")
        if transcript.endswith("done"):
            return Simple(intent="finish")
        if transcript.endswith("fifty"):
            return reading("50")
        if transcript.endswith("fifteen"):
            return reading("15")
        raise InterpreterError("unknown")


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


class Server:
    def __init__(
        self,
        path: Path,
        speaking: Callable[[str], float] = lambda _: 0.3,
        **limits: Any,
    ) -> None:
        self.db = path
        self.clock = Clock()
        settings = ServerSettings(
            "key", "model", TOKEN, "h.app", str(path), phone_hash_key="k", **limits
        )
        app = create_app(settings, Phone(), clock=self.clock, speaking=speaking, tick=0.01)
        self.client = TestClient(app)

    @contextmanager
    def call(self) -> Iterator[Any]:
        signature = RequestValidator(TOKEN).compute_signature(WS, {})
        with self.client.websocket_connect("/ws", headers={"x-twilio-signature": signature}) as ws:
            yield ws

    def say(self, ws: Any, text: str, *, after: float = 5.0) -> None:
        self.clock.now += after
        ws.send_json({"type": "prompt", "voicePrompt": text, "last": True})

    def heard(self, ws: Any) -> str:
        data = ws.receive_json()
        assert data["type"] == "text" and data["last"] is True
        return str(data["token"])

    def rows(self, sql: str = "SELECT value FROM readings ORDER BY id") -> list[Any]:
        return [row[0] for row in sqlite3.connect(self.db).execute(sql)]


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    server = Server(tmp_path / "test.db")
    with server.client:
        yield server


def post(server: Server, signature: str | None) -> Any:
    headers = {"x-twilio-signature": signature} if signature else {}
    return server.client.post("/twiml", data={"CallSid": "CA1", "CallerCity": ""}, headers=headers)


def test_twiml(server: Server) -> None:
    params = {"CallSid": "CA1", "CallerCity": ""}
    signature = RequestValidator(TOKEN).compute_signature("https://h.app/twiml", params)
    response = post(server, signature)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/xml")
    relay = ET.fromstring(response.text).find("./Connect/ConversationRelay")
    assert relay is not None and relay.attrib["url"] == WS
    assert relay.attrib["welcomeGreeting"].startswith("Lab Line, an AI logging assistant.")
    assert "kelvin" in relay.attrib["hints"] and "temperature" in relay.attrib["hints"]


@pytest.mark.parametrize("signature", [None, "wrong"])
def test_twiml_refuses(server: Server, signature: str | None) -> None:
    assert post(server, signature).status_code == 403


@pytest.mark.parametrize("headers", [{}, {"x-twilio-signature": "wrong"}])
def test_websocket_refuses(server: Server, headers: dict[str, str]) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        server.client.websocket_connect("/ws", headers=headers),
    ):
        pass
    assert server.rows("SELECT id FROM runs") == []


def test_one_reading(server: Server) -> None:
    with server.call() as ws:
        ws.send_json({"type": "setup", "from": "+440000000000"})
        server.say(ws, "fifteen")
        assert server.heard(ws) == A15
        server.say(ws, "yes")
        assert server.heard(ws) == "Saved. Next?"
        assert server.rows() == ["15"]


def test_yes_straight_after_sending_saves_nothing(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        server.say(ws, "yes", after=0.2)
        assert server.heard(ws) == A15
        assert server.rows() == []


def test_yes_after_an_interrupt_saves_nothing(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": "Fifteen"})
        server.say(ws, "yes")
        assert server.heard(ws) == A15
        assert server.rows() == []


def test_yes_while_still_thinking_saves_nothing(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "slow fifteen")
        server.say(ws, "yes", after=0)
        assert server.heard(ws) == A15
        assert server.heard(ws) == A15
        assert server.rows() == []


def test_hang_up_during_a_slow_turn(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "slow fifteen")
    time.sleep(0.5)
    assert server.rows() == []
    assert server.rows("SELECT ended_at IS NOT NULL FROM runs") == [1]


def test_finish_waits_then_ends(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "done")
        assert "Your run code is" in server.heard(ws)
        started = time.monotonic()
        assert ws.receive_json() == {"type": "end"}
        assert time.monotonic() - started >= 0.2


def test_interrupted_goodbye_is_said_again_once(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "done")
        goodbye = server.heard(ws)
        ws.send_json({"type": "interrupt"})
        assert server.heard(ws) == goodbye
        ws.send_json({"type": "interrupt"})
        assert ws.receive_json() == {"type": "end"}


def test_two_calls_stay_apart(server: Server) -> None:
    with server.call() as first, server.call() as second:
        server.say(first, "fifteen")
        server.heard(first)
        server.say(second, "yes")
        assert server.heard(second) == SORRY
        server.say(first, "yes")
        assert server.heard(first) == "Saved. Next?"
    assert len(server.rows("SELECT id FROM runs")) == 2


def test_junk_and_crashes_do_not_end_the_call(
    server: Server, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="labline")
    with server.call() as ws:
        ws.send_text("not json")
        ws.send_bytes(b"\x00")
        ws.send_json({"type": "error", "description": "something"})
        server.say(ws, "crash")
        assert server.heard(ws) == SORRY
        server.say(ws, "fifteen")
        assert server.heard(ws) == A15
    assert "RuntimeError" in caplog.text
    for secret in ("secret", "fifteen", "Fifteen"):
        assert secret not in caplog.text


def test_yes_while_an_earlier_reply_is_still_playing(tmp_path: Path) -> None:
    server = Server(tmp_path / "test.db", speaking_seconds)
    with server.client, server.call() as ws:
        server.say(ws, "slow fifteen")
        server.say(ws, "no fifty", after=0)
        first = server.heard(ws)
        assert server.heard(ws).startswith("Fifty")
        # Long enough for the second read-back alone, but the first is still being spoken.
        server.say(ws, "yes", after=speaking_seconds(first) - 0.2)
        assert server.heard(ws).startswith("Fifty")
        assert server.rows() == []


def test_twilio_errors_are_logged_without_what_they_quote(
    server: Server, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="labline")
    with server.call() as ws:
        description = 'Invalid message received: {"token": "Fifteen grams"}'
        ws.send_json({"type": "error", "description": description})
        server.say(ws, "fifteen")
        server.heard(ws)
    assert "Invalid message received" in caplog.text
    assert "Fifteen" not in caplog.text


def test_no_access_log(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    settings = ServerSettings("key", "model", TOKEN, "h.app", ":memory:")
    monkeypatch.setattr("labline.main.load_server_settings", lambda: settings)
    monkeypatch.setattr("labline.gemini.gemini_generate", lambda *_: None)
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: seen.update(kwargs))
    main()
    assert seen["access_log"] is False and seen["host"] == "127.0.0.1"


def key(ws: Any, digits: str) -> None:
    for digit in digits:
        ws.send_json({"type": "dtmf", "digit": digit})


def interrupt(ws: Any, heard: str) -> None:
    ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": heard})


def quiet() -> None:
    time.sleep(0.1)  # several ticks, so a timer that was going to fire has fired


def test_interrupt_after_the_value_still_allows_yes(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        server.clock.now += 5
        interrupt(ws, "Fifteen, one five, grams. Mass,")
        server.say(ws, "yes", after=0)
        assert server.heard(ws) == "Saved. Next?"


def test_a_match_does_not_skip_the_time_check(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        interrupt(ws, "Fifteen, one five, grams.")
        server.say(ws, "yes", after=0.1)
        assert server.heard(ws) == A15


def test_a_match_does_not_clear_an_earlier_cut_off(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        interrupt(ws, "Fifteen")
        server.clock.now += 1
        interrupt(ws, "Fifteen, one five, grams.")
        server.say(ws, "yes")
        assert server.heard(ws) == A15


def test_key_1_goes_through_the_heard_check(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        key(ws, "1")
        assert server.heard(ws) == A15
        server.clock.now += 5
        key(ws, "1")
        assert server.heard(ws) == "Saved. Next?"
        assert server.rows() == ["15"]


def test_typing_over_the_phone(server: Server, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="labline")
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        key(ws, "2")
        assert server.heard(ws).startswith("Type the value")
        key(ws, "73*25#")
        assert server.heard(ws).startswith("Seventy-three point two five")
        server.say(ws, "yes")
        assert server.heard(ws) == "Saved. Next?"
        assert server.rows() == ["73.25"]
    assert "73" not in caplog.text


def test_silence_asks_then_ends(server: Server) -> None:
    with server.call() as ws:
        server.clock.now += 14
        quiet()
        server.clock.now += 2
        assert server.heard(ws) == "Are you still there?"
        server.clock.now += 14
        quiet()
        server.clock.now += 2
        assert server.heard(ws).startswith("I'll end the call now. You didn't log any readings.")
        assert ws.receive_json() == {"type": "end"}


def test_speaking_restarts_the_silence(server: Server) -> None:
    with server.call() as ws:
        server.clock.now += 16
        assert server.heard(ws) == "Are you still there?"
        server.say(ws, "fifteen", after=1)
        assert server.heard(ws) == A15
        server.clock.now += 16
        assert server.heard(ws) == "Are you still there?"


def test_yes_to_are_you_there_does_not_save(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        server.clock.now += 17
        assert server.heard(ws) == "Are you still there?"
        server.say(ws, "yes")
        assert server.heard(ws) == A15
        assert server.rows() == []


def test_no_silence_question_over_the_greeting(tmp_path: Path) -> None:
    server = Server(tmp_path / "test.db", lambda text: 30.0 if "AI logging" in text else 0.3)
    with server.client, server.call() as ws:
        server.clock.now += 40
        quiet()
        server.say(ws, "fifteen", after=0)
        assert server.heard(ws) == A15


def keep_talking(server: Server, ws: Any, until: float) -> None:
    """Passes time without ever going quiet for long enough to be asked."""
    while server.clock.now < until:
        server.say(ws, "mumble", after=min(10.0, until - server.clock.now))
        server.heard(ws)


def test_warning_then_end(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        start = server.clock.now - 5
        keep_talking(server, ws, start + 295)
        server.clock.now = start + 301
        assert server.heard(ws) == "One minute left."
        server.say(ws, "yes", after=1)
        assert "Fifteen" in server.heard(ws)
        assert server.rows() == []
        keep_talking(server, ws, start + 355)
        server.clock.now = start + 361
        goodbye = server.heard(ws)
        assert goodbye.startswith("That's all the time for this call. I didn't save")
        assert ws.receive_json() == {"type": "end"}
        assert server.rows() == []


def test_limit_falls_due_during_a_slow_turn(server: Server) -> None:
    with server.call() as ws:
        quiet()
        server.say(ws, "slow fifteen", after=1)
        time.sleep(0.05)
        server.clock.now += 400
        assert server.heard(ws) == A15  # the turn finishes first
        assert server.heard(ws).startswith("That's all the time")
        assert ws.receive_json() == {"type": "end"}


def test_slow_turn_is_not_silence(server: Server) -> None:
    with server.call() as ws:
        server.say(ws, "slow fifteen", after=1)
        time.sleep(0.05)
        server.clock.now += 20
        assert server.heard(ws) == A15
        quiet()
        server.say(ws, "mumble", after=1)
        assert server.heard(ws).startswith(SORRY)


def signed_twiml(server: Server) -> str:
    url = "https://h.app/twiml"
    signature = RequestValidator(TOKEN).compute_signature(url, {"CallSid": "CA1", "CallerCity": ""})
    return str(post(server, signature).text)


def test_concurrent_limit(tmp_path: Path) -> None:
    server = Server(tmp_path / "test.db", max_concurrent_calls=1)
    with server.client:
        with server.call():
            assert "<Hangup" in signed_twiml(server)
            with server.call() as second:
                assert server.heard(second).startswith("Lab Line is busy")
                assert second.receive_json() == {"type": "end"}
            assert len(server.rows("SELECT id FROM runs")) == 1
        time.sleep(0.1)
        assert "<ConversationRelay" in signed_twiml(server)


def test_daily_limit(tmp_path: Path) -> None:
    server = Server(tmp_path / "test.db", max_calls_per_day=1)
    with server.client:
        assert "<ConversationRelay" in signed_twiml(server)
        with server.call():
            pass
        assert "<Say" in signed_twiml(server)
        db = sqlite3.connect(server.db)
        with db:
            db.execute("UPDATE runs SET started_at = '2000-01-01T00:00:00.000+00:00'")
        assert "<ConversationRelay" in signed_twiml(server)


def break_store(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    def fail(*_: object) -> None:
        raise sqlite3.OperationalError("secret detail")

    monkeypatch.setattr(f"labline.store.Store.{name}", fail)


def test_a_broken_database_ends_the_call(
    server: Server, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with server.call() as ws:
        server.say(ws, "fifteen")
        server.heard(ws)
        break_store(monkeypatch, "readings")  # the goodbye can't be written
        server.clock.now += 400
        assert ws.receive_json() == {"type": "end"}
    assert "OperationalError" in caplog.text and "secret" not in caplog.text


def test_goodbye_survives_a_failed_end_time(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    break_store(monkeypatch, "end_run")
    with server.call() as ws:
        server.say(ws, "done")
        assert "Your run code is" in server.heard(ws)
        assert ws.receive_json() == {"type": "end"}


def test_interrupt_from_an_earlier_reply_does_not_count(tmp_path: Path) -> None:
    server = Server(tmp_path / "test.db", speaking_seconds)
    with server.client, server.call() as ws:
        server.say(ws, "slow fifteen", after=20)
        ws.send_json(
            {"type": "interrupt", "utteranceUntilInterrupt": "Fifteen, one five, grams."}
        )
        time.sleep(0.05)
        server.clock.now += 1  # the read-back starts after that interrupt arrived
        server.heard(ws)
        server.say(ws, "yes", after=30)
        assert server.heard(ws).startswith("Fifteen")
        assert server.rows() == []


def test_link_over_the_phone(server: Server, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="labline")
    store = Store(str(server.db))
    code = store.new_link_code("browser")
    with server.call() as ws:
        ws.send_json({"type": "setup", "from": "+447700900123"})
        key(ws, f"{code}#")
        assert server.heard(ws).startswith("Your phone is linked.")
    with server.call() as ws:
        ws.send_json({"type": "setup", "from": "+447700900123"})
        server.say(ws, "done")
        assert "on your linked page" in server.heard(ws)
    assert len(store.linked_runs("browser")) == 2
    database = "\n".join(sqlite3.connect(server.db).iterdump())
    assert "7700900123" not in database + caplog.text and code not in caplog.text


def test_old_runs_are_deleted_at_start(tmp_path: Path) -> None:
    store = Store(str(tmp_path / "test.db"))
    store.start_run()
    with store._db:
        store._db.execute("UPDATE runs SET started_at = '2000-01-01T00:00:00.000+00:00'")
    server = Server(tmp_path / "test.db")
    with server.client:
        assert server.rows("SELECT id FROM runs") == []


def test_the_host_and_port_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    settings = ServerSettings(
        "key", "model", TOKEN, "h.app", ":memory:", host="0.0.0.0", port=9000
    )  # fmt: skip
    monkeypatch.setattr("labline.main.load_server_settings", lambda: settings)
    monkeypatch.setattr("labline.gemini.gemini_generate", lambda *_: None)
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: seen.update(kwargs))
    main()
    assert (seen["host"], seen["port"], seen["access_log"]) == ("0.0.0.0", 9000, False)
