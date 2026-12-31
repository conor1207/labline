import asyncio
import csv
import io
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from labline.config import ServerSettings
from labline.interpreter import parse_request
from labline.main import create_app
from labline.session import Session, take_turn
from labline.store import NewReading, Store


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Unused:
    async def interpret(self, transcript: str) -> Any:
        raise AssertionError


class Site:
    def __init__(self, path: Path, trust_proxy: bool = False) -> None:
        self.store = Store(str(path))
        self.clock = Clock()
        settings = ServerSettings(
            "key", "model", "token", "h.app", str(path), phone_hash_key="k",
            phone_number="+1 555 0100", trust_proxy=trust_proxy,
        )  # fmt: skip
        app = create_app(settings, Unused(), clock=self.clock)
        self.client = TestClient(app, base_url="https://testserver")

    def run(self, *values: str, sample: str = "A") -> tuple[int, str]:
        run_id, code = self.store.start_run()
        self.store.save_readings(
            run_id,
            [
                NewReading(sample, "mass", Decimal(v), "g", None, f"mass {v}", "voice")
                for v in values
            ],
        )
        return run_id, code


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    site = Site(tmp_path / "test.db")
    with site.client:
        yield site


def test_home(site: Site) -> None:
    page = site.client.get("/").text
    assert "+1 555 0100" in page and 'name="code"' in page and 'action="/link"' in page
    assert site.client.get("/health").text == "ok"


def test_run_page(site: Site) -> None:
    run_id, code = site.run("15.20", "9")
    site.store.undo_last(run_id)
    site.store.add_note(run_id, "crucible cracked")
    store = site.store
    store.save_readings(
        run_id,
        [NewReading("B", "mass", Decimal(50), "g", "Over three times.", "fifty", "keypad")],
    )
    page = site.client.get(f"/runs/{code}").text
    for text in ["15.20", "mass 15.20", "Over three times.", "Flagged", "crucible cracked"]:
        assert text in page
    assert "<s>9</s>" in page and "removed" in page
    assert '<th scope="col">What I heard</th>' in page


def test_caller_text_is_escaped(site: Site) -> None:
    run_id, code = site.run("1", sample="<script>x</script>")
    site.store.add_note(run_id, "<img src=x>")
    page = site.client.get(f"/runs/{code}").text
    assert "<script>x" not in page and "<img src" not in page
    assert "&lt;img src=x&gt;" in page


def test_live_run_reloads(site: Site) -> None:
    run_id, code = site.run("1")
    refresh = 'http-equiv="refresh"'
    assert refresh in site.client.get(f"/runs/{code}").text
    assert refresh not in site.client.get(f"/runs/{code}?live=0").text
    site.store.end_run(run_id)
    assert refresh not in site.client.get(f"/runs/{code}").text


def test_an_abandoned_run_stops_reloading(site: Site) -> None:
    _, code = site.run("1")
    old = (datetime.now(UTC) - timedelta(minutes=8)).isoformat(timespec="milliseconds")
    with site.store._db:
        site.store._db.execute("UPDATE runs SET started_at = ?", (old,))
    assert 'http-equiv="refresh"' not in site.client.get(f"/runs/{code}").text


def test_find(site: Site) -> None:
    _, code = site.run("1")
    response = site.client.post("/find", data={"code": f" {code[:3]} {code[3:]}"})
    assert response.url.path == f"/runs/{code}"
    assert site.client.post("/find", data={"code": "abc"}).status_code == 404


@pytest.mark.parametrize("url", ["/runs/{}", "/runs/{}.csv"])
def test_wrong_guesses_are_limited(site: Site, url: str) -> None:
    _, code = site.run("1")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(10):
        assert site.client.get(url.format(wrong)).status_code == 404
    assert site.client.get(url.format(code)).status_code == 429
    assert site.client.post("/find", data={"code": code}).status_code == 429
    site.clock.now += 61
    assert site.client.get(url.format(code)).status_code == 200


def test_right_codes_are_not_guesses(site: Site) -> None:
    _, code = site.run("1")
    for _ in range(30):
        assert site.client.get(f"/runs/{code}").status_code == 200


@pytest.mark.parametrize(("trust", "blocked"), [(True, 200), (False, 429)])
def test_visitor_address(tmp_path: Path, trust: bool, blocked: int) -> None:
    site = Site(tmp_path / "test.db", trust_proxy=trust)
    with site.client:
        _, code = site.run("1")
        for _ in range(10):
            site.client.get("/runs/999999x", headers={"x-real-ip": "1.1.1.1"})
            site.client.get("/runs/000001", headers={"x-real-ip": "1.1.1.1"})
        response = site.client.get(f"/runs/{code}", headers={"x-real-ip": "2.2.2.2"})
        assert response.status_code == blocked


def code_shown(page: str) -> str:
    match = re.search(r'<strong class="code">(\d{6})</strong>', page)
    assert match is not None
    return match.group(1)


def test_link_a_browser(site: Site) -> None:
    response = site.client.post("/link")
    cookie = response.history[0].headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert response.url.path == "/my"
    link_code = code_shown(response.text)
    assert site.store.link(link_code, "phone")
    run_id, code = site.run("15")
    site.store.attach(run_id, "phone")
    page = site.client.get("/my").text
    assert f"/runs/{code}" in page and "15" in page and 'http-equiv="refresh"' in page
    stored = "\n".join(site.store._db.iterdump())
    assert site.client.cookies["labline"] not in stored
    site.client.post("/unlink")
    assert not site.store.visible_on_a_page(run_id)


def test_another_browser_sees_nothing(site: Site) -> None:
    site.client.post("/link")
    link_code = site.store._db.execute("SELECT code FROM link_codes").fetchone()[0]
    site.store.link(link_code, "phone")
    run_id, code = site.run("15")
    site.store.attach(run_id, "phone")
    site.client.cookies.clear()
    assert code not in site.client.get("/my").text


@pytest.mark.parametrize(
    "headers",
    [{"origin": "https://evil.example"}, {"sec-fetch-site": "cross-site"}],
)
def test_other_sites_cannot_post(site: Site, headers: dict[str, str]) -> None:
    assert site.client.post("/link", headers=headers).status_code == 403
    assert site.client.post("/unlink", headers=headers).status_code == 403


def rows(site: Site, code: str) -> list[dict[str, str]]:
    response = site.client.get(f"/runs/{code}.csv")
    assert response.headers["content-type"].startswith("text/csv")
    assert f"labline-{code}.csv" in response.headers["content-disposition"]
    assert response.content.startswith(b"\xef\xbb\xbf")  # or Excel garbles °C and µm
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_csv_keeps_precision_from_the_request(site: Site) -> None:
    session = Session(site.store)

    class Reads:
        async def interpret(self, transcript: str) -> Any:
            return parse_request(
                '{"intent":"log","readings":'
                '[{"sample":"A","quantity":"mass","value":"15.20","unit":"g"}]}'
            )

    asyncio.run(take_turn(session, Reads(), "fifteen point two zero grams"))
    asyncio.run(take_turn(session, Reads(), "yes"))
    assert rows(site, session.code)[0]["value"] == "15.20"


@pytest.mark.parametrize("text", ["=1+1", "+x", "-x", "@x", "\tx"])
def test_csv_formulas_are_defused(site: Site, text: str) -> None:
    run_id, code = site.store.start_run()
    site.store.save_readings(
        run_id, [NewReading(text, "temperature", Decimal(-20), "°C", text, text, "voice")]
    )
    row = rows(site, code)[0]
    assert row["sample"] == row["flag"] == row["heard"] == f"'{text}"
    assert row["value"] == "-20"


def test_csv_marks_removed(site: Site) -> None:
    run_id, code = site.run("1", "2")
    site.store.undo_last(run_id)
    assert [row["removed"] for row in rows(site, code)] == ["", "yes"]


def test_each_visit_keeps_the_browser_remembered(site: Site) -> None:
    site.client.post("/link")
    cookie = site.client.get("/my").headers["set-cookie"].lower()
    assert f"max-age={400 * 86400}" in cookie
    assert "httponly" in cookie and "secure" in cookie


def test_older_runs_are_still_listed(site: Site) -> None:
    site.client.post("/link")
    link_code = site.store._db.execute("SELECT code FROM link_codes").fetchone()[0]
    site.store.link(link_code, "phone")
    codes = []
    for _ in range(22):
        run_id, code = site.run("15")
        site.store.attach(run_id, "phone")
        codes.append(code)
    page = site.client.get("/my").text
    assert all(f'href="/runs/{code}"' in page for code in codes)
    assert page.count("<table>") == 20
