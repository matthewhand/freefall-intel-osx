import json
import math
import os
import re
import statistics
import tempfile
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path.home() / "Library/Application Support/Freefall/Stays"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(t, root=ROOT):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as f:
        json.dump(t, f, ensure_ascii=False)
    os.replace(f.name, root / (t["id"] + ".json"))


def trip(
    city,
    start,
    end,
    adults=2,
    currency="AUD",
    limit=20,
    activity="",
    coords="",
    sample=False,
    live=False,
    routing=False,
):
    nights = (date.fromisoformat(end) - date.fromisoformat(start)).days
    if not sample and date.fromisoformat(start) < date.today():
        raise ValueError("Choose a future check-in date.")
    if not 1 <= nights <= 30 or not 1 <= int(adults) <= 10 or not 1 <= int(limit) <= 50:
        raise ValueError("Use 1–30 nights, 1–10 adults and 1–50 results per site.")
    if not city.strip() or len(city) > 100 or currency not in {"AUD", "USD", "EUR", "GBP", "NZD"}:
        raise ValueError("Check city and currency.")
    point = coordinates(coords) if coords else None
    return dict(
        id=uuid.uuid4().hex,
        city=city.strip(),
        start=start,
        end=end,
        adults=int(adults),
        nights=nights,
        currency=currency,
        limit=int(limit),
        activity=activity[:120],
        point=point,
        sample=sample,
        created=now(),
        sources={},
        offers=[],
        stage="search",
        approvals=[],
        live=bool(live and not sample),
        routing=bool(routing and point and not sample),
    )


def coordinates(s):
    lat, lon = map(float, s.split(","))
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Invalid coordinates")
    return [lat, lon]


def km(a, b):
    if not a or not b:
        return ""
    x, y, u, v = map(math.radians, [*a, *b])
    h = math.sin((x - u) / 2) ** 2 + math.cos(x) * math.cos(u) * math.sin((y - v) / 2) ** 2
    return round(12742 * math.asin(math.sqrt(min(1, h))), 2)


def directions(t, item):
    if not t["activity"]:
        return ""
    return "https://www.google.com/maps/dir/?" + urlencode(
        dict(api=1, origin=item["name"] + ", " + t["city"], destination=t["activity"] + ", " + t["city"])
    )


def enrich(item):
    lines = item["detail"].splitlines()
    for line in lines:
        if "Show on map" in line:
            item["area"] = line.split("Show on map")[0]
        if line.startswith("Scored "):
            item["rating"] = line.split()[-1]
        if re.search(
            r"taxes|charges|fees|members-only|sign in for|free cancellation|no prepayment|breakfast included",
            line,
            re.I,
        ):
            item["terms"] = (item.get("terms", "") + " · " + line).strip(" ·")
    for i, line in enumerate(lines):
        if i and re.match(
            r"^(?:Beds?:|Multiple bed types|[0-9]+ beds? |[0-9]+ (?:large |extra-|single|double|sofa|bunk)|Entire |Private room •)",
            line,
            re.I,
        ):
            item["room"] = lines[i - 1]
            break
    if "extra" not in item and item.get("total"):
        fee = re.search(r"\+([A-Z]{3})\s*([0-9,]+(?:\.\d+)?) taxes and charges", item["detail"])
        if fee and fee[1] in item.get("quote", ""):
            item["extra"] = float(fee[2].replace(",", ""))
            item["total"] += item["extra"]
            item["terms"] = item["terms"].replace(fee[0], f"Includes {fee[1]} {fee[2]} added taxes")
    item["seen"] = now()
    return item


def band(t):
    prices = sorted(o["total"] for o in t["offers"] if o.get("total"))
    if not prices:
        return []
    return [prices[0], statistics.median(prices), prices[-1]]


def approve(t, low, high, ids):
    if t["stage"] not in {"prices", "reviewed", "paused"} or not 0 <= low <= high < 10000000:
        raise ValueError("Check price range and workflow stage.")
    if not ids or not set(ids) <= set(range(len(t["offers"]))):
        raise ValueError("Select listings to approve.")
    picked = [t["offers"][i] for i in sorted(set(ids))]
    if any(not x["total"] or not low <= x["total"] <= high for x in picked):
        raise ValueError("Selection contains a missing or out-of-range price.")
    t["approvals"].append(dict(low=low, high=high, at=now(), ids=sorted(set(ids))))
    for x in picked:
        x["approved"] = x["total"]
        x["status"] = "Queued"
    t["stage"] = "review"


def authorized(t, i):
    x = t["offers"][i]
    return (
        t["stage"] == "review"
        and x.get("approved") == x["total"]
        and bool(x["total"])
        and any(i in a["ids"] and a["low"] <= x["total"] <= a["high"] for a in t["approvals"])
    )


def stats(x):
    photos = x["photos"]
    checked = [p for p in photos if p.get("result") in {"Tub visible", "Not visible", "Unclear"}]
    positive = [p for p in checked if p["result"] == "Tub visible"]
    if positive:
        result = (
            "Tub in room photos" if any(p.get("scope") == "Quoted room" for p in positive) else "Tub in property photos"
        )
    elif any(p["result"] == "Unclear" for p in checked):
        result = "Unclear"
    elif checked:
        result = "Not visible in reviewed photos"
    else:
        result = "Not inspected"
    return result, len(checked), len(photos), positive


def amenity(x):
    lines = set(line.strip().lower() for line in x.get("amenities", "").splitlines())
    for name in ("spa bath", "bathtub", "bath", "bath or shower", "shower"):
        if name in lines:
            return name.capitalize()
    return ""


def listed(x):
    if not x.get("amenities"):
        return "Not checked"
    wording = amenity(x)
    if wording in {"Bath", "Bathtub", "Spa bath"}:
        return "Yes"
    if wording == "Bath or shower":
        return "Ambiguous"
    return "Not listed in room amenities"


def reference_price(x):
    matched = re.search(r"original price [A-Z]{3}\s*([0-9,]+(?:\.\d+)?)", x["detail"], re.I)
    return float(matched[1].replace(",", "")) if matched else ""
