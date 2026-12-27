"""Offline sign-off, vision and export checks. No external credentials."""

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
    assert len(data[0]) == 27
    assert len(export.table(t).splitlines()) == 5
    from freefall.stays import sheets

    assert len(sheets.data(t)[0]) == 26
    assert all(len(row) == 26 for row in sheets.data(t))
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
        for p, im in batch:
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
