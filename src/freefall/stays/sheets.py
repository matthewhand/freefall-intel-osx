"""One Google Sheets browser tab per trip, refreshed from local checkpoints."""

import json
import os
import re
import tempfile
from .records import ROOT, now, listed, stats
from .export import clean, rows
from .routes import HEADERS, transport

ORIGIN = "https://docs.google.com"
BASE = ORIGIN + "/spreadsheets/"
LINKS = ROOT / "links"


def data(t):
    source = rows(t)
    headers = [
        "Property",
        "Stay " + t["currency"],
        "Bathtub photo verdict",
        "Photos reviewed",
        "Photos collected",
        "Status",
        "Room type",
        "Evidence",
        "Photo",
        "Listing",
        "Bathtub listed",
        "Room amenity wording",
        "km to " + (t["activity"] or "activity"),
        "Conditions",
        "Tub photos",
        "Rating",
        "Area",
        "Source",
        "Check-in",
        "Check-out",
        "Adults",
        "Quote UTC",
        "Directions",
        "Availability",
        "Updated UTC",
        "Gallery coverage",
        *HEADERS,
    ]
    result = [list(map(clean, headers))]
    for row, x in zip(source[1:], t["offers"]):
        status = x["status"]
        if status == "Queued" and x["photos"]:
            status = "Gallery ready" if not row[4] else "In progress"
        if status == "Awaiting approval":
            status = "Outside selection"
        result.append(
            [
                row[0],
                row[2],
                row[3],
                row[4] if x["photos"] else "",
                row[5] if x["photos"] else "",
                status,
                row[1],
                row[8],
                row[9],
                row[10],
                listed(x),
                row[24],
                row[6],
                row[15],
                len(stats(x)[3]) if row[4] else "",
                row[13],
                row[12],
                *row[16:23],
                x.get("reviewed_at", ""),
                row[26] or (x.get("scope", "") if x["photos"] else ""),
                *map(clean, transport(t, x)),
            ]
        )
    return result


def ref(key):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Bad local ID")
    return LINKS / (key + ".json")


def url_for(key):
    f = ref(key)
    if not f.exists():
        return ""
    url = json.loads(f.read_text())["url"]
    if not re.fullmatch(r"https://docs.google.com/spreadsheets/d/[A-Za-z0-9_-]+/edit", url):
        raise ValueError("Invalid sheet URL")
    return url


def remember(key, url):
    LINKS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=LINKS, delete=False) as f:
        json.dump(dict(url=url, created=now()), f)
    os.replace(f.name, ref(key))


class Mirror:
    def __init__(self, context, t):
        if t["sample"]:
            raise ValueError("Sample trips cannot be uploaded")
        self.key = t["id"]
        self.previous = []
        self.page = p = context.new_page()
        p.set_default_timeout(30000)
        existing = url_for(self.key)
        reusable = next((tab for tab in context.pages if existing and tab.url.startswith(existing)), None)
        if reusable:
            p.close()
            self.page = p = reusable
        else:
            p.goto(existing or BASE + "create", wait_until="domcontentloaded", timeout=120000)
        p.wait_for_url(re.compile(r"^https://docs.google.com/spreadsheets/d/[A-Za-z0-9_-]+/edit"), timeout=95000)
        self.url = p.url.split("/edit")[0] + "/edit"
        if existing and existing != self.url:
            raise ValueError("Unexpected sheet")
        if not existing:
            remember(self.key, self.url)
        title = p.locator("input.docs-title-input").first
        title.wait_for(state="attached", timeout=65000)
        if not existing or title.input_value().startswith("Untitled"):
            title.fill(f"Freefall - {t['city']} - {t['start']}")
            title.press("Enter")
        self.box = p.locator('#t-name-box, input.waffle-name-box, input[aria-label="Name box"]').first
        self.box.wait_for(state="visible", timeout=60000)
        p.wait_for_timeout(3200)
        p.keyboard.press("Escape")
        p.wait_for_timeout(500)

    def select(self, cell):
        if not self.page.url.startswith(self.url):
            raise ValueError("Sheet tab changed")
        self.box.fill(cell)
        self.box.press("Enter")
        self.page.wait_for_timeout(450)

    def value(self, cell):
        self.select(cell)
        return self.page.locator("#t-formula-bar-input").first.inner_text(timeout=8000).strip()

    def sync(self, t):
        if t["id"] != self.key or t["sample"]:
            raise ValueError("Trip mismatch")
        current = data(t)
        if current == self.previous or len(current) < 2:
            return
        p = self.page
        if self.previous:
            changed = [i for i, row in enumerate(current) if i >= len(self.previous) or self.previous[i] != row]
            if not changed:
                return
            start, end = min(changed), max(changed)
        else:
            start, end = 0, len(current) - 1
        selected = current[start : end + 1]
        text = "\n".join("\t".join(str(v) for v in row) for row in selected)
        if self.previous and start > 0 and self.value("A" + str(start + 1)) != str(self.previous[start][0]):
            raise ValueError("Row order changed, sync paused")
        self.select("A" + str(start + 1))
        # Browser-scoped paste. Never read or replace the system clipboard.
        p.evaluate(
            """value=>{
            const dt=new DataTransfer();
            dt.setData('text/plain',value);
            const top=document.activeElement;
            const dest=top.contentDocument?.activeElement||top;
            if(!dest.classList.contains('cell-input')) throw Error('Sheet editor not focused');
            dest.dispatchEvent(new ClipboardEvent('paste',
              {bubbles:true,cancelable:true,clipboardData:dt}));
        }""",
            text,
        )
        p.wait_for_timeout(1800)
        for cell, expected in [("A" + str(end + 1), current[end][0]), ("D" + str(end + 1), current[end][3])]:
            if self.value(cell) != str(expected):
                raise ValueError("Google Sheets read-back failed at " + cell)
        if not self.previous:
            if self.value("AR1") != HEADERS[-1]:
                raise ValueError("Routes header verification failed")
            for i, row in enumerate(current[1:], start=2):
                if row[8] and self.value("I" + str(i)) != row[8]:
                    raise ValueError("Photo URL verification failed")
        for i in range(max(1, start), end + 1):
            row = current[i]
            if row[14] or (self.previous and start == end):
                for col, idx in [("C", 2), ("K", 10), ("O", 14)]:
                    if self.value(col + str(i + 1)) != str(row[idx]):
                        raise ValueError("Verdict verification failed at " + col + str(i + 1))
                if row[27] and self.value("AB" + str(i + 1)).replace(",", "") != str(row[27]):
                    raise ValueError("Walk verification failed")
                from .audit import Audit

                x = t["offers"][i - 1]
                Audit(x, []).log(
                    "sheet",
                    url=self.url,
                    row=i + 1,
                    verdict=row[2],
                    listed=row[10],
                    tub_photos=row[14],
                    reviewed=row[3],
                    found=row[4],
                    batches=sorted(set(p["audit"] for p in x["photos"] if p.get("audit"))),
                )
        self.previous = current
        self.select("A1")
