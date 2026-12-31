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
    def __init__(self, path: Path, speaking: Callable[[str], float] = lambda _: 0.3) -> None:
        self.db = path
        self.clock = Clock()
        settings = ServerSettings("key", "model", TOKEN, "h.app", str(path))
        app = create_app(settings, Phone(), clock=self.clock, speaking=speaking)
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
