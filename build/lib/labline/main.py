"""The server: the web pages, the TwiML route and the Conversation Relay WebSocket.

    python -m labline.main

Nothing here logs what a caller said, their number or any secret.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect

from labline import gemini
from labline.checks import QUANTITIES
from labline.config import ConfigError, ServerSettings, load_server_settings
from labline.interpreter import Interpreter
from labline.linking import phone_hash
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
from labline.session import GREETING, SORRY, Reply, Session, take_turn
from labline.signature import matching_variant, signed_by_twilio
from labline.speech import UNIT_NAMES
from labline.store import Store
from labline.web import add_web_routes

log = logging.getLogger("labline")

BUSY = "Lab Line is busy right now. Please call again later."
STILL_THERE = "Are you still there?"
ONE_MINUTE = "One minute left."
NO_REPLY = "I'll end the call now."
OUT_OF_TIME = "That's all the time for this call."

SILENCE_SECONDS = 15.0  # before asking, and again before hanging up
WARNING_SECONDS = 5 * 60.0
LIMIT_SECONDS = 6 * 60.0
KEEP = timedelta(days=30)

HINTS = [*QUANTITIES, *dict.fromkeys(names[1] for names in UNIT_NAMES.values()), "sample"]

async def _delete_old_daily(store: Store) -> None:
    while True:
        await asyncio.sleep(86_400)
        try:
            store.delete_old(datetime.now(UTC) - KEEP)
        except Exception as error:  # try again tomorrow
            log.error("Could not delete old runs (%s)", type(error).__name__)


Clock = Callable[[], float]
Speaking = Callable[[str], float]
# Each message with the time it arrived.
Inbox = asyncio.Queue[tuple[float, Prompt | Interrupted | Digit]]


class Call:
    """One phone call: takes messages one at a time and sends each reply before the next."""

    def __init__(
        self,
        websocket: WebSocket,
        session: Session,
        interpreter: Interpreter,
        clock: Clock,
        speaking: Speaking,
        tick: float,
        hash_key: str,
    ) -> None:
        self._hash_key = hash_key
        self._websocket = websocket
        self._session = session
        self._interpreter = interpreter
        self._clock = clock
        self._speaking = speaking
        self._tick = tick  # how often the timers are looked at
        self._inbox: Inbox = asyncio.Queue()
        # A prompt that arrived before this moment can't be answering the last read-back.
        self._heard_by = 0.0
        # When Twilio should finish speaking everything sent so far.
        # Twilio speaks the greeting itself, so it is counted from the start.
        self._started = clock()
        self._playing_until = self._started + speaking(GREETING)
        # When the last read-back starts playing, and what of it must be heard.
        self._read_back = (0.0, "")
        self._last_heard_from = self._started
        self._asked_if_there = False
        self._warned = False

    async def run(self) -> None:
        worker = asyncio.create_task(self._work())
        try:
            await self._read()
        finally:
            # The caller has gone. Pending readings are dropped before anything else runs.
            self._session.hang_up()
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker

    async def _read(self) -> None:
        while True:
            data = await self._websocket.receive()
            if data["type"] == "websocket.disconnect":
                return
            message = parse_message(data.get("text") or "")
            if isinstance(message, Setup):
                # Hashed at once. The number goes no further than this line.
                self._session.caller_identified(phone_hash(message.caller, self._hash_key))
            elif isinstance(message, RelayError):
                # Only the start: what follows a colon can quote our message back.
                log.warning("Twilio reported an error: %s", message.description.split(":")[0])
            elif message is not None:
                if isinstance(message, Interrupted):
                    self._playing_until = self._clock()  # Twilio has stopped speaking
                self._inbox.put_nowait((self._clock(), message))

    async def _work(self) -> None:
        try:
            while True:
                reply = await self._next_reply()
                if reply is None:
                    continue
                await self._send(reply)
                if reply.end:
                    await self._finish(reply)
                    return
        except (WebSocketDisconnect, RuntimeError) as error:  # the socket closed under us
            log.info("Call closed while replying (%s)", type(error).__name__)
        except Exception as error:  # better to hang up than to leave the caller in silence
            log.error("Call failed (%s)", type(error).__name__)
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                await self._websocket.send_text(end_message())

    async def _next_reply(self) -> Reply | None:
        """What to say next: the answer to a message, or something a timer calls for."""
        timed = self._timed()
        if timed is not None:
            return timed
        try:
            async with asyncio.timeout(self._tick):
                arrived, message = await self._inbox.get()
        except TimeoutError:
            return None
        self._last_heard_from = arrived
        self._asked_if_there = False
        if isinstance(message, Interrupted):
            start, must_hear = self._read_back
            # A full match only avoids a new re-read. It never undoes anything.
            if not (arrived >= start and heard_all(must_hear, message.heard)):
                self._session.require_reread()
            return None
        if arrived < self._heard_by:
            self._session.require_reread()
        if isinstance(message, Digit):
            return self._session.press(message.digit)
        return await self._reply_to(message.text)

    def _timed(self) -> Reply | None:
        """Runs between messages, never during a turn."""
        now = self._clock()
        if now - self._started >= LIMIT_SECONDS:
            return self._session.close_now(OUT_OF_TIME)
        if now - self._started >= WARNING_SECONDS and not self._warned:
            self._warned = True
            # A yes after this may be answering the warning.
            self._session.require_reread()
            return Reply(ONE_MINUTE)
        quiet_since = max(self._playing_until, self._last_heard_from)
        if now - quiet_since >= SILENCE_SECONDS and self._inbox.empty():
            if self._asked_if_there:
                return self._session.close_now(NO_REPLY)
            self._asked_if_there = True
            self._session.require_reread()
            return Reply(STILL_THERE)
        return None

    async def _reply_to(self, text: str) -> Reply:
        try:
            return await take_turn(self._session, self._interpreter, text)
        except Exception as error:  # an apology is better than silence
            # The type only: the message could quote the caller.
            log.error("Turn failed (%s)", type(error).__name__)
            self._session.require_reread()
            return Reply(SORRY)

    async def _send(self, reply: Reply) -> None:
        if reply.text:
            # It starts only after whatever is still being spoken.
            start = max(self._clock(), self._playing_until)
            if reply.must_hear:
                self._heard_by = start + self._speaking(reply.must_hear)
                self._read_back = (start, reply.must_hear)
            self._playing_until = start + self._speaking(reply.text)
            await self._websocket.send_text(text_message(reply.text))

    async def _finish(self, reply: Reply) -> None:
        """Lets the run code be heard before hanging up. Says it once more if talked over."""
        repeated = False
        while True:
            try:
                async with asyncio.timeout(self._playing_until - self._clock()):
                    while True:
                        _, message = await self._inbox.get()
                        if isinstance(message, Interrupted) and not repeated:
                            break
            except TimeoutError:
                break
            repeated = True
            await self._send(reply)
        await self._websocket.send_text(end_message())


def create_app(
    settings: ServerSettings,
    interpreter: Interpreter,
    *,
    clock: Clock = time.monotonic,
    speaking: Speaking = speaking_seconds,
    tick: float = 0.5,
) -> FastAPI:
    token, host = settings.twilio_auth_token, settings.public_host
    # Signed addresses come from our own setting, never from the request's headers.
    twiml_url, ws_url = f"https://{host}/twiml", f"wss://{host}/ws"

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.store = Store(settings.database_path)  # in the event loop's thread
        app.state.store.delete_old(datetime.now(UTC) - KEEP)
        daily = asyncio.create_task(_delete_old_daily(app.state.store))
        yield
        daily.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await daily
        app.state.store.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def trusted(url: str, params: dict[str, str], signature: str | None) -> bool:
        if signed_by_twilio(token, url, params, signature):
            return True
        variant = matching_variant(token, url, params, signature)
        log.warning("Bad signature for %s. Near match: %s", url, variant)
        return False

    open_calls = 0

    def full(store: Store) -> bool:
        midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return (
            open_calls >= settings.max_concurrent_calls
            or store.runs_since(midnight) >= settings.max_calls_per_day
        )

    @app.post("/twiml")
    async def answer(request: Request) -> Response:
        form = await request.form()
        params = {name: str(value) for name, value in form.items()}
        if not trusted(twiml_url, params, request.headers.get("x-twilio-signature")):
            return Response(status_code=403)
        if full(request.app.state.store):
            return Response(busy_twiml(BUSY), media_type="text/xml")
        return Response(twiml(ws_url, GREETING, HINTS), media_type="text/xml")

    @app.websocket("/ws")
    async def relay(websocket: WebSocket) -> None:
        if not trusted(ws_url, {}, websocket.headers.get("x-twilio-signature")):
            await websocket.close(code=1008)
            return
        nonlocal open_calls
        store = websocket.app.state.store
        # Checked and claimed with no await in between, so two calls can't take one place.
        if full(store):
            await websocket.accept()
            await turn_away(websocket)
            return
        open_calls += 1
        try:
            await websocket.accept()
            session = Session(store)
            key = settings.phone_hash_key
            await Call(websocket, session, interpreter, clock, speaking, tick, key).run()
        finally:
            open_calls -= 1

    async def turn_away(websocket: WebSocket) -> None:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await websocket.send_text(text_message(BUSY))
            await asyncio.sleep(speaking(BUSY))
            await websocket.send_text(end_message())
            while (await websocket.receive())["type"] != "websocket.disconnect":
                pass

    add_web_routes(app, settings, clock)
    return app


def main() -> None:
    # Libraries stay quiet: their chattier levels can include request contents.
    logging.basicConfig(level=logging.WARNING)
    log.setLevel(logging.INFO)
    try:
        settings = load_server_settings()
    except ConfigError as error:
        raise SystemExit(str(error)) from None
    generate = gemini.gemini_generate(settings.gemini_api_key, settings.gemini_model)
    app = create_app(settings, gemini.GeminiInterpreter(generate))
    # By default only this computer can connect, and the tunnel forwards to it. A host sets HOST.
    # No access log: a webhook set to GET would put the caller's number in the address.
    uvicorn.run(app, host=settings.host, port=settings.port, access_log=False)


if __name__ == "__main__":
    main()
