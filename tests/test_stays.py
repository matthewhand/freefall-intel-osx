"""Offline sign-off, vision and export checks. No external credentials."""

import json
import threading

import httpx
import pytest
from PIL import Image

from freefall import instant
from freefall.stays import records as r
from freefall.stays import desk, export, vision


def sample():
    t = r.trip("Test", "2099-01-01", "2099-01-04", activity="Museum", coords="0,1")
    for price in (150, 350, 550, None):
        t["offers"].append(
            r.enrich(
                dict(
                    name="=1+1",
                    detail="Queen Room\n2 beds (singles)",
                    site="Booking.com",
                    url="https://www.booking.com/hotel/au/demo",
                    total=price,
                    photos=[],
                    status="Awaiting approval",
                )
            )
        )
    t["stage"] = "prices"
    return t


def test_selection_gate():
    t = sample()
    assert r.band(t) == [150, 350, 550]
    assert not r.authorized(t, 0)
    for invalid in ([0, 2], [-1], [], [3]):
        with pytest.raises(ValueError):
            r.approve(t, 100, 400, invalid)
    assert not t["approvals"]
    r.approve(t, 100, 400, [1])
    assert r.authorized(t, 1)
    assert not r.authorized(t, 0)
    t["offers"][1]["total"] = 351
    assert not r.authorized(t, 1)
    assert r.km([0, 0], t["point"]) == 111.19
    assert r.km(None, t["point"]) == ""
    assert t["offers"][1]["room"] == "Queen Room"


def test_photos_failures_and_resume():
    x = sample()["offers"][0]
    x["photos"] = [dict(url=str(i)) for i in [1, 1, 2, 3]]

    def get(url):
        if url == "2":
            raise ValueError
        return Image.new("RGB", (150, 150), (int(url) * 40, 0, 0))

    def fake(batch):
        for p, _ in batch:
            p.update(result="Not visible", evidence="")

    vision.scan(x, fetch=get, classify=fake)
    assert r.stats(x)[:3] == ("Not visible in reviewed photos", 2, 4)
    assert x["status"] == "Partial"
    assert x["photos"][1]["error"] == "Duplicate"
    x["photos"][0]["result"] = "Tub visible"
    vision.scan(x, fetch=get, classify=fake)
    assert len(r.stats(x)[3]) == 1


def test_sheets_raw_verify():
    t = sample()
    data = export.rows(t)
    assert data[1][0] == "'=1+1"
    assert len(data[0]) == 29
    assert len(export.table(t).splitlines()) == 5
    from freefall.stays import sheets

    assert len(sheets.data(t)[0]) == 44
    assert all(len(row) == 44 for row in sheets.data(t))
    t["sample"] = True
    with pytest.raises(ValueError):
        sheets.Mirror(None, t)


def test_standalone_tax():
    x = r.enrich(dict(detail="Queen room\n1 double bed\n+AUD 39 taxes and charges", total=300, quote="AUD 300"))
    assert x["total"] == 339
    assert r.enrich(x)["total"] == 339


def test_sheet_identity(tmp_path, monkeypatch):
    from freefall.stays import sheets

    monkeypatch.setattr(sheets, "LINKS", tmp_path)
    key = sample()["id"]
    assert not sheets.url_for(key)
    sheets.remember(key, "https://docs.google.com/spreadsheets/d/abc/edit")
    assert sheets.url_for(key).endswith("/abc/edit")
    sheets.remember(key, "https://example.org/")
    with pytest.raises(ValueError):
        sheets.url_for(key)


def test_no_unapproved_gallery(monkeypatch):
    pytest.importorskip("playwright")
    from freefall.stays import jobs
    from contextlib import nullcontext

    t = sample()
    r.approve(t, 100, 400, [1])
    monkeypatch.setattr(jobs, "save", lambda t: None)
    monkeypatch.setattr(jobs, "browser", lambda **kw: nullcontext(None))

    def scan(x, checkpoint):
        x["status"] = "Reviewed"

    monkeypatch.setattr(jobs, "scan", scan)
    for x in t["offers"]:
        x["photos"] = [dict(url="fixture")]
    jobs.investigate(t, threading.Event())
    assert [i for i, x in enumerate(t["offers"]) if x["status"] == "Reviewed"] == [1]


def test_url_and_prices():
    pytest.importorskip("playwright")
    from freefall.stays.browser import safe, price, valid_image

    assert not safe("Booking.com", "https://www.booking.com.bad.example/")
    assert not valid_image("https://localhost/images/hotel/img.jpg")
    assert price("AUD 1,200 AUD 900", "Booking.com", "AUD") == 900
    assert price("$590", "Booking.com", "AUD") is None
    assert price("AUD 1,230 per night", "Airbnb", "AUD") is None
    assert price("AUD 1,230 for 3 nights", "Airbnb", "AUD") == 1230


def test_private_launch():
    url = desk.launch()
    assert instant.plan(instant.Intent("open", text=url), 1200, 760) == [f'open "{url}"']
    with httpx.Client(trust_env=False) as c:
        assert c.post(url, json={"action": "get"}).status_code == 403
        assert c.get(url, headers={"Host": "different"}).status_code == 404


def test_retry_confirms_failed_candidate_alone():
    x = sample()["offers"][0]
    x["photos"] = [
        {"url": "1", "result": "Unclear", "evidence": "Individual verification failed"},
        {"url": "2"},
    ]
    batches = []

    def classify(batch):
        batches.append([p["url"] for p, im in batch])
        for p, _im in batch:
            p.update(result="Not visible", evidence="")

    vision.scan(x, fetch=lambda u: Image.new("RGB", (150, 150), (0, int(u), 0)), classify=classify)
    assert batches == [["1"], ["2"]]
    assert x["status"] == "Reviewed"


def test_cli_reuses_browser_for_search_sheets_and_demo(monkeypatch):
    pytest.importorskip("playwright")
    from freefall.stays import jobs
    from freefall.stays.sample import DemoPages

    context = object()
    monkeypatch.setattr(jobs.shared, "context", context, raising=False)
    t = sample()
    for live in (True, False):
        t["live"] = live
        with jobs.session(t) as c:
            assert c is context
    t["sample"] = True
    with jobs.session(t) as c:
        assert isinstance(c, DemoPages) and c.context is context


@pytest.mark.parametrize("size", [(220, 900), (1024, 140), (500, 500)])
def test_grid_preserves_all_corners_and_centres_image(size):
    from PIL import ImageDraw, ImageChops, ImageOps

    source = Image.new("RGB", size, "orange")
    pen = ImageDraw.Draw(source)
    for (x, y), colour in zip(
        [(0, 0), (size[0] - 1, 0), (0, size[1] - 1), (size[0] - 1, size[1] - 1)], ["red", "green", "blue", "purple"]
    ):
        pen.ellipse((x - 30, y - 30, x + 30, y + 30), fill=colour)
    grid = vision.contact([source])
    tile = ImageOps.contain(source, (378, 267))
    x = (384 - tile.width) // 2
    y = 29 + (267 - tile.height) // 2
    actual = grid.crop((x, y, x + tile.width, y + tile.height))
    assert ImageChops.difference(tile, actual).getbbox() is None
    assert len(set(actual.getpixel((u, v)) for u in (0, tile.width - 1) for v in (0, tile.height - 1))) == 4


@pytest.mark.parametrize(
    "text,wording",
    [
        ("Private bathroom\nBath\nShower", "Yes"),
        ("Bath or shower", "Ambiguous"),
        ("Shower\nBathrobe", "Not listed in room amenities"),
        ("", "Not checked"),
    ],
)
def test_claim_is_separate_from_photos(text, wording):
    from freefall.stays.sheets import data

    t = sample()
    x = t["offers"][0]
    x["amenities"] = text
    assert r.listed(x) == wording
    assert data(t)[1][3:5] == ["", ""]
    x["photos"] = [{"scope": "Property", "result": "Tub visible", "url": "fixture"}]
    assert data(t)[1][10] == wording
    assert data(t)[1][14] == 1


def test_audit_matches_tile_numbers_to_individual_photos(monkeypatch, tmp_path):
    from freefall.stays import audit

    class Model:
        class timing:
            truncated = False

        async def stream(self, messages, **kwargs):
            if "Which photos" in messages[0].content:
                yield '{"candidates":[2]}'
            else:
                yield '{"tub":"yes","evidence":"white rim and basin"}'

    selected = iter(["litellm:fixture-a", "litellm:fixture-b"])
    monkeypatch.setattr(vision, "app_model", lambda: next(selected))
    monkeypatch.setenv("FREEFALL_PROVIDER", "litellm:stale")
    calls = []

    def provider(spec, config):
        assert spec == config.provider
        calls.append(spec)
        return Model()

    monkeypatch.setattr(vision, "get_provider", provider)
    original = audit.Audit
    monkeypatch.setattr(audit, "Audit", lambda x, records: original(x, records, root=tmp_path))
    batch = [({"number": n, "scope": "Quoted room"}, Image.new("RGB", (160, 300))) for n in [10, 11]]
    vision.review(batch, item={"name": "Fixture"})
    events = [json.loads(line) for line in (tmp_path / "Audit" / "muse.jsonl").read_text().splitlines()]
    assert [e["event"] for e in events] == ["prompt", "response", "prompt", "response", "verdict"]
    assert events[2]["photos"][0]["number"] == 11
    assert events[3]["request"] == events[2]["request"]
    assert events[4]["photos"][1]["result"] == "Tub visible"
    assert events[4]["photos"][0]["result"] == "Not visible"
    assert "white rim" in events[3]["response"]
    assert calls == ["litellm:fixture-a"] * 2
    assert events[0]["model"] == events[2]["model"] == batch[0][0]["model"] == calls[0]
    vision.review(batch[:1])
    assert calls[-1] == batch[0][0]["model"] == "litellm:fixture-b"


def test_route_units_and_fare_rules(tmp_path, monkeypatch):
    from freefall.stays import routes
    from freefall.stays.sheets import data

    monkeypatch.setattr(routes, "ROUTES", tmp_path)
    t = sample()
    x = t["offers"][0]
    t["city"] = "Hobart, Australia"
    x["point"] = [0.25, 1.25]

    def fake(url, **params):
        assert "1.250000,0.250000;1.000000,0.000000" in url
        return httpx.Response(
            200,
            json={
                "code": "Ok",
                "routes": [{"duration": 279.8, "distance": 349.6}],
                "waypoints": [{"distance": 1}, {"distance": 5}],
            },
            request=httpx.Request("GET", url),
        )

    walk = routes.street_route(x["point"], t["point"], "foot", get=fake)
    assert (walk["metres"], walk["minutes"]) == (350, 5)
    car = dict(walk, metres=408, minutes=2)
    routes.cache_file(t, x).write_text(json.dumps(dict(foot=walk, car=car)))
    assert data(t)[1][26:34] == ["Museum", 350, 5, 0, 408, 2, 6.41, "AUD"]
    assert routes.estimate("Not a city", car) == ["", "", "", ""]
    assert routes.estimate("Kyoto", dict(car, metres=1001))[0] == 600
    assert routes.estimate("Bangkok", dict(car, metres=25000))[0] == ""
    t["adults"] = 6
    assert data(t)[1][32] == ""
    assert "travelmode=transit" in data(t)[1][36]


def test_audit_excludes_other_listing_and_incomplete_line(tmp_path):
    from freefall.stays.audit import Audit, for_trip

    t = sample()
    Audit(t["offers"][0], [], tmp_path).log("sheet", row=2)
    Audit(dict(url="other"), [], tmp_path).log("sheet", row=8)
    with (tmp_path / "Audit" / "muse.jsonl").open("a") as f:
        f.write('{"event":')
    assert [e["row"] for e in for_trip(t, tmp_path)] == [2]


def test_retry_fetch_failure_cannot_reuse_previous_photo():
    x = {
        "photos": [
            {"url": "one"},
            {"url": "missing", "result": "Unclear", "evidence": "Individual verification failed"},
        ]
    }

    def fetch(url):
        if url == "missing":
            raise TimeoutError
        return Image.new("RGB", (150, 150))

    seen = []
    vision.scan(x, fetch=fetch, classify=lambda batch: seen.extend(p["url"] for p, im in batch))
    assert seen == ["one"]
    assert x["status"] == "Partial"
    assert x["photos"][1]["error"] == "TimeoutError"


def test_incomplete_grid_falls_back_to_individual_images(monkeypatch, tmp_path):
    from freefall.stays import audit

    original = audit.Audit
    monkeypatch.setattr(audit, "Audit", lambda x, records: original(x, records, root=tmp_path))
    calls = []

    monkeypatch.setattr(vision, "app_model", lambda: "litellm:fixture")

    async def inspect(images, audit, config):
        assert config.provider == "litellm:fixture"
        calls.append(len(images))
        if len(images) > 1:
            raise ValueError("Incomplete vision answer")
        return [("Not visible", "No bath")]

    monkeypatch.setattr(vision, "inspect", inspect)
    batch = [({"number": i}, Image.new("RGB", (150, 150))) for i in [1, 2]]
    vision.review(batch)
    assert calls == [2, 1, 1]
    assert batch[0][0]["audit"] != batch[1][0]["audit"]
    assert all(p["result"] == "Not visible" for p, _ in batch)


def test_southeast_asia_transport_scope():
    from freefall.stays.routes import estimate

    car = {"metres": 2500, "minutes": 6}
    assert estimate("George Town, Penang, Malaysia", car)[:2] == [11.5, "MYR"]
    assert not estimate("George Town, Cayman Islands", car)[0]
    assert estimate("Ubud, Bali", car)[:2] == [55000, "IDR"]
    assert estimate("Da Nang, Vietnam", car)[:2] == [39000, "VND"]
    for city in ("George Town, Penang", "Ubud", "Da Nang"):
        assert not estimate(city, dict(car, metres=13000))[0]


def test_daytime_meter_steps_and_dates():
    from freefall.stays.routes import METERS, estimate

    for city, (base, included, step, source) in METERS.items():
        assert estimate(city, {"metres": included})[0] == base
        assert estimate(city, {"metres": included + step})[0] == base + 100
        assert estimate(city, {"metres": included + step + 1})[0] == base + 200
        assert source.startswith("https://")
    assert estimate("Sapporo, Japan", {"metres": 900}, "2027-01-19")[:2] == [720, "JPY"]
    assert estimate("Sapporo", {"metres": 900}, "2027-03-27")[0] == 600
    assert estimate("Seoul", {"metres": 1601})[:2] == [4900, "KRW"]
    assert estimate("Singapore", {"metres": 1400}, "2027-02-28")[0] == 4.87
    assert estimate("Singapore", {"metres": 1400}, "2027-03-01")[0] == 4.86


@pytest.mark.parametrize(
    "name,expected", [("LiteLLM", "litellm"), ("OpenAI", "openai"), ("Local", "ollama"), ("ChatGPT plan", "chatgpt")]
)
def test_photo_selection_reads_freefall_preferences(monkeypatch, name, expected):
    from types import SimpleNamespace

    import freefall.cli

    def run(argv, **kwargs):
        assert argv == ["/usr/bin/defaults", "export", freefall.cli.APP_ID, "-"]
        return SimpleNamespace(stdout=vision.plistlib.dumps({"provider": name, "model": " test:vision "}))

    monkeypatch.setattr(vision.sys, "platform", "darwin")
    monkeypatch.setattr(vision.subprocess, "run", run)
    assert vision.vision_config().provider == expected + ":test:vision"


def test_photo_selection_without_app_uses_explicit_config(monkeypatch):
    monkeypatch.setattr(vision, "app_model", lambda: None)
    monkeypatch.setenv("FREEFALL_PROVIDER", "openai-compatible:test")
    assert vision.vision_config().provider == "openai-compatible:test"
    monkeypatch.setenv("FREEFALL_PROVIDER", "fake:demo")
    with pytest.raises(ValueError, match="vision model"):
        vision.vision_config()


def test_per_site_delay_and_human_check():
    from freefall.stays.pacing import Pacer, SitePaused

    now = [0]
    guard = Pacer(lambda: now[0], lambda delay: now.__setitem__(0, now[0] + delay))
    guard.before("Expedia")
    guard.before("Booking.com")
    assert now[0] == 0
    guard.before("Booking.com")
    assert now[0] == 20
    guard.before("Expedia")
    assert now[0] == 60
    guard.check("Expedia", "Sign in for this price")
    with pytest.raises(SitePaused):
        guard.check("Expedia", "Show us your human side...")
    with pytest.raises(SitePaused):
        guard.before("Expedia")
    guard.before("Booking.com")
    assert now[0] == 60


@pytest.mark.parametrize("status", [403, 429])
def test_access_status_stops_navigation(status):
    from freefall.stays.pacing import Pacer, SitePaused

    guard = Pacer()
    with pytest.raises(SitePaused):
        guard.check("Booking.com", status=status)
    with pytest.raises(SitePaused):
        guard.before("Booking.com")


def test_challenge_stops_following_gallery(monkeypatch):
    pytest.importorskip("playwright")
    from contextlib import nullcontext
    from types import SimpleNamespace
    from freefall.stays import jobs
    from freefall.stays.pacing import SitePaused

    calls = []
    t = sample()
    r.approve(t, 100, 400, [0, 1])
    context = SimpleNamespace(new_page=lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(jobs, "session", lambda trip: nullcontext(context))
    monkeypatch.setattr(jobs, "save", lambda trip: None)

    def blocked(page, item, **kwargs):
        calls.append(item["name"])
        raise SitePaused("Human check")

    monkeypatch.setattr(jobs, "gallery", blocked)
    jobs.investigate(t, threading.Event())
    assert t["stage"] == "paused"
    assert len(calls) == 1
    assert t["offers"][0]["status"] == "Human check"
    assert t["offers"][1]["status"] == "Queued"


def test_desk_server_binds_without_hostname_lookup(monkeypatch):
    import socket

    from freefall.stays.desk import DeskServer, Handler

    def unexpected_lookup(*args):
        raise AssertionError("loopback bind attempted a reverse lookup")

    monkeypatch.setattr(socket, "getfqdn", unexpected_lookup)
    with DeskServer(("127.0.0.1", 0), Handler) as server:
        assert server.server_name == "127.0.0.1"
        assert server.server_port > 0
