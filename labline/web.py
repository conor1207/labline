"""The web pages: a run by its code, a linked browser's runs, and CSV download.

Jinja escapes everything it puts in a page.
"""

import csv
import hashlib
import io
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from jinja2 import Environment, PackageLoader

from labline.config import ServerSettings
from labline.store import Run, SavedReading, Store

COOKIE = "labline"
LIVE_FOR = timedelta(minutes=7)  # calls end at 6, so a run older than this is over
GUESSES_A_MINUTE = 10
NOT_FOUND = "No log has that code. Check the six digits."
TOO_MANY = "Too many wrong codes. Wait a minute and try again."


@dataclass(frozen=True)
class Log:
    readings: list[SavedReading]
    notes: list[str]


class Guesses:
    """Wrong codes per visitor in the last minute."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._wrong: dict[str, list[float]] = {}

    def _recent(self, visitor: str) -> list[float]:
        since = self._clock() - 60
        return [at for at in self._wrong.get(visitor, []) if at > since]

    def blocked(self, visitor: str) -> bool:
        return len(self._recent(visitor)) >= GUESSES_A_MINUTE

    def wrong(self, visitor: str) -> None:
        if len(self._wrong) > 10_000:  # forget quiet visitors rather than grow for ever
            self._wrong = {v: times for v in self._wrong if (times := self._recent(v))}
        self._wrong[visitor] = [*self._recent(visitor), self._clock()]


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _text_cell(text: str) -> str:
    """Stops a spreadsheet running caller text as a formula."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def _is_live(run: Run) -> bool:
    started = datetime.fromisoformat(run.started_at)
    return run.ended_at is None and datetime.now(UTC) - started < LIVE_FOR


def add_web_routes(app: FastAPI, settings: ServerSettings, clock: Callable[[], float]) -> None:
    pages = Environment(loader=PackageLoader("labline"), autoescape=True)
    guesses = Guesses(clock)

    def store() -> Store:
        opened: Store = app.state.store
        return opened

    def page(name: str, status: int = 200, **values: object) -> Response:
        html = pages.get_template(name).render(phone_number=settings.phone_number, **values)
        return Response(
            html,
            status_code=status,
            media_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'",
            },
        )

    def remember(response: Response, secret: str) -> None:
        # Renewed on every visit. A linked caller is not told a run code, so losing this
        # would lose the page.
        response.set_cookie(
            COOKIE, secret, max_age=400 * 86400, httponly=True, secure=True, samesite="lax"
        )

    def log_of(run: Run) -> Log:
        return Log(store().readings(run.id, include_removed=True), store().notes(run.id))

    def visitor(request: Request) -> str:
        if settings.trust_proxy and "x-real-ip" in request.headers:
            return request.headers["x-real-ip"]
        return request.client.host if request.client else ""

    def look_up(request: Request, code: str) -> Run | Response:
        """The run, or the page to show instead. Once blocked, right codes are refused too."""
        who = visitor(request)
        if guesses.blocked(who):
            return page("home.html", 429, message=TOO_MANY)
        run = store().run_by_code(code) if re.fullmatch(r"[0-9]{6}", code) else None
        if run is None:
            guesses.wrong(who)
            return page("home.html", 404, message=NOT_FOUND)
        return run

    def from_this_site(request: Request) -> bool:
        if request.headers.get("sec-fetch-site") == "cross-site":
            return False
        origin = request.headers.get("origin")
        return origin is None or urlsplit(origin).netloc == request.headers.get("host")

    @app.get("/")
    async def home() -> Response:
        return page("home.html")

    @app.get("/health")
    async def health() -> Response:
        return PlainTextResponse("ok")

    @app.post("/find")
    async def find(request: Request) -> Response:
        typed = str((await request.form()).get("code", ""))
        found = look_up(request, "".join(typed.split()))
        if isinstance(found, Response):
            return found
        return RedirectResponse(f"/runs/{found.code}", status_code=303)

    # Before the page route, which would otherwise take "123456.csv" as a code.
    @app.get("/runs/{code}.csv")
    async def download(request: Request, code: str) -> Response:
        found = look_up(request, code)
        if isinstance(found, Response):
            return found
        out = io.StringIO()
        out.write("\ufeff")  # tells Excel the file is UTF-8
        rows = csv.writer(out)
        rows.writerow(
            ["time", "sample", "quantity", "value", "unit", "flag", "heard", "entry method",
             "removed"]
        )  # fmt: skip
        for r in store().readings(found.id, include_removed=True):
            rows.writerow(
                [r.created_at, _text_cell(r.sample), _text_cell(r.quantity), f"{r.value:f}",
                 _text_cell(r.unit), _text_cell(r.flag_reason or ""), _text_cell(r.heard),
                 r.entry_method, "yes" if r.removed_at else ""]
            )  # fmt: skip
        return Response(
            out.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="labline-{found.code}.csv"'},
        )

    @app.get("/runs/{code}")
    async def show(request: Request, code: str, live: int = 1) -> Response:
        found = look_up(request, code)
        if isinstance(found, Response):
            return found
        reload = bool(live) and _is_live(found)
        return page("run.html", run=found, log=log_of(found), reload=reload)

    @app.get("/my")
    async def mine(request: Request, live: int = 1) -> Response:
        secret = request.cookies.get(COOKIE)
        browser = _hash(secret) if secret else None
        runs = store().linked_runs(browser) if browser else []
        response = page(
            "linked.html",
            link_code=store().pending_code(browser) if browser else None,
            runs=[(run, log_of(run)) for run in runs[:20]],
            older=runs[20:],
            reload=bool(live) and browser is not None,
        )
        if secret:
            remember(response, secret)
        return response

    @app.post("/link")
    async def link(request: Request) -> Response:
        if not from_this_site(request):
            return Response(status_code=403)
        secret = request.cookies.get(COOKIE) or secrets.token_urlsafe(32)
        store().new_link_code(_hash(secret))
        response = RedirectResponse("/my", status_code=303)
        remember(response, secret)
        return response

    @app.post("/unlink")
    async def unlink(request: Request) -> Response:
        if not from_this_site(request):
            return Response(status_code=403)
        secret = request.cookies.get(COOKIE)
        if secret:
            store().unlink(_hash(secret))
        return RedirectResponse("/my", status_code=303)
