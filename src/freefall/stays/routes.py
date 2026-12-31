"""Street routes from OpenStreetMap. Share only public coordinates."""

import hashlib
import json
import math
import os
import tempfile
import time
from urllib.parse import urlencode

import httpx

from .records import ROOT, now, coordinates

AGENT = "Freefall accommodation research (+https://github.com/matthewhand/freefall-intel-osx)"
ATTRIBUTION = "© OpenStreetMap contributors, routing by FOSSGIS / OSRM"
CREDIT_URL = "https://www.openstreetmap.org/copyright"
FIX_URL = "https://www.openstreetmap.org/fixthemap"
SERVICE = "https://routing.openstreetmap.de"
ROUTES = ROOT / "Routes"


def point(pair):
    lat, lon = coordinates(",".join(map(str, pair)))
    return f"{lat:.6f},{lon:.6f}"


def maps(t, x, mode):
    start = point(x["point"]) if x.get("point") else x["name"] + ", " + t["city"]
    end = point(t["point"]) if t.get("point") else t["activity"] + ", " + t["city"]
    return "https://www.google.com/maps/dir/?" + urlencode(dict(api=1, origin=start, destination=end, travelmode=mode))


def street_route(a, b, mode, get=httpx.get):
    if mode not in {"foot", "car"}:
        raise ValueError("Unknown routing mode")
    path = ";".join(",".join(reversed(point(pair).split(","))) for pair in (a, b))
    url = f"{SERVICE}/routed-{mode}/route/v1/driving/{path}?overview=false"
    response = get(url, headers={"User-Agent": AGENT}, timeout=25, trust_env=False)
    response.raise_for_status()
    result = response.json()
    if result.get("code") != "Ok":
        raise ValueError("No route")
    r = result["routes"][0]
    snap = [round(w["distance"]) for w in result["waypoints"]]
    if len(snap) != 2 or max(snap) > 350 or r["distance"] <= 0:
        raise ValueError("Check route endpoints")
    return dict(metres=round(r["distance"]), minutes=math.ceil(r["duration"] / 60), snap=snap, at=now(), source=url)


def cache_file(t, x):
    key = point(x["point"]) + "-" + point(t["point"])
    return ROUTES / (hashlib.sha256(key.encode()).hexdigest() + ".json")


def cached(t, x):
    if not t.get("point") or not x.get("point"):
        return {}
    file = cache_file(t, x)
    return json.loads(file.read_text()) if file.exists() else {}


def calculate(t, x, spacing=3):
    if not t.get("point") or not x.get("point"):
        return {}
    ROUTES.mkdir(mode=0o700, parents=True, exist_ok=True)
    routes = cached(t, x)
    for mode in ("foot", "car"):
        if mode in routes:
            continue
        time.sleep(max(1.5, spacing))
        routes[mode] = street_route(x["point"], t["point"], mode)
        with tempfile.NamedTemporaryFile(mode="w", dir=ROUTES, delete=False) as f:
            json.dump(routes, f)
        os.replace(f.name, cache_file(t, x))
    return routes


# Reference rates only. Do not apply a different city's tariff or quote a booked fare.
RATES = {
    "hobart": (
        "AUD",
        "5.40 + 2.47/km",
        "https://www.transport.tas.gov.au/public_transport/taxis_and_ride_sourcing/calculating_your_fare",
    ),
    "melbourne": (
        "AUD",
        "5.25 + 2.037/km",
        "https://safetransport.vic.gov.au/wp-content/uploads/2025/09/ST084_-Passenger-Fares-Metro_From-23-September-2025.pdf",
    ),
    "sydney": (
        "AUD",
        "5.17 + 2.61/km for 12 km, then 2.37/km",
        "https://transportnsw.info/travel-info/ways-to-get-around/taxi-hire-vehicle/rank-hail-taxi-fares-charges",
    ),
    "prague": ("CZK", "Conventional taxi cap 60 + 36/km", "https://prague.eu/en/getting-around/"),
    "buenos aires": (
        "ARS",
        "1920 + 192 per 200 m",
        "https://buenosaires.gob.ar/movilidad-e-infraestructura/movilidad/tarifas",
    ),
    "lisbon": (
        "EUR",
        "2 + 0.58/km + 0.28/min",
        "https://diariodarepublica.pt/dr/detalhe/regulamento/1324-a-2026-1179982900",
    ),
    "bangkok": (
        "THB",
        "Standard car 35 for 1 km, then 6.50/km to 10 km and 7/km to 20 km",
        "https://thailand.go.th/public/index.php/issue-focus-detail/009_127",
    ),
    "da nang": (
        "VND",
        "Car reference 30,500 up to 2 km + 17,000/km to 12 km",
        "https://gayogayo.com/en/guides/da-nang-grab-green-sm-taxi-fares",
    ),
    "george town": (
        "MYR",
        "Penang heritage zone short Grab ride, MYR 8–15 midpoint, check pickup",
        "https://riderchris.com/george-town-penang-travel-guide-local-food-heritage/",
    ),
    "ubud": (
        "IDR",
        "Local short car ride, IDR 40,000–70,000 midpoint, check pickup restrictions",
        "https://accessiapass.com/en/blog/grab-gojek-di-bali-di-mana-tidak-boleh-dijemput",
    ),
    "kyoto": ("JPY", "Miyako 500 for 1 km, then 100 per 279 m", "https://www.117385.com/en/taxi/"),
}


# Base fare, included metres, metres per 100 units, reference.
METERS = {
    "tokyo": (500, 1000, 232, "https://taxi-tokyo.or.jp/call/pricelist.html"),
    "osaka": (600, 1200, 231, "https://www.osakataxi.or.jp/fare/"),
    "kobe": (500, 850, 225, "https://kobetaxi.jp/price/"),
    "sapporo": (600, 1050, 272, "https://www.sk-taxi.or.jp/taxi-service/guide/"),
    "nagoya": (500, 910, 232, "https://www.meitakyo.com/price/"),
    "hiroshima": (700, 1150, 300, "https://www.hiroko-group.co.jp/taxi/unchin.html"),
    "kanazawa": (700, 1220, 226, "https://www.taxi-ishikawa.jp/fare/index.html"),
    "fukuoka": (600, 1100, 287, "https://www.taxi-fukcty.or.jp/charge/"),
    "seoul": (4800, 1600, 131, "https://english.seoul.go.kr/policy/transportation/modes-of-transport/taxi/"),
}


def estimate(city, car, start=""):
    location = city.lower()
    city = location.split(",")[0].strip()
    if city == "george town" and "penang" not in location:
        return [""] * 4
    if car and city in METERS:
        base, included, step, url = METERS[city]
        total = base + 100 * math.ceil(max(0, car["metres"] - included) / step)
        tariff = f"{base} for {included} m, then 100 per {step} m"
        if city == "tokyo":
            tariff += " (23 wards)"
        if city == "sapporo" and start and (start[5:] >= "12-10" or start[5:] <= "03-26"):
            total = round(total * 1.2)
            tariff += ", approx. 20% winter uplift"
        limit = {"tokyo": 9000, "kanazawa": 9000, "sapporo": 7000, "fukuoka": 9000}.get(city)
        if limit and total > limit:
            total -= round((total - limit) * 0.1)
            tariff += f", 10% off excess over {limit}"
        return [total, "KRW" if city == "seoul" else "JPY", tariff, url]
    if car and city == "singapore" and car["metres"] <= 10000:
        unit = 0.27 if "2026-03-24" <= start <= "2027-02-28" else 0.26
        steps = math.ceil(max(0, car["metres"] - 1000) / 400)
        return [
            round(4.60 + steps * unit, 2),
            "SGD",
            f"CDG Prius off-peak 4.60 for 1 km, then {unit} per 400 m, excludes surcharges",
            "https://www.cdgtaxi.com.sg/fares_oct/",
        ]
    if not car or city not in RATES:
        return ["", "", "", ""]
    m = car["metres"]
    k = m / 1000
    if k > {"bangkok": 20, "george town": 3, "ubud": 5, "da nang": 12}.get(city, math.inf):
        return ["", "", "", ""]
    total = {
        "da nang": round(30_500 + 17_000 * max(0, k - 2), -2),
        "george town": 11.5,
        "ubud": 55_000,
        "hobart": 5.4 + 2.47 * k,
        "melbourne": 5.25 + 2.037 * k,
        "sydney": 5.17 + 2.61 * min(k, 12) + 2.37 * max(0, k - 12),
        "prague": 60 + 36 * k,
        "buenos aires": 1920 + 192 * math.ceil(m / 200),
        "lisbon": 2 + 0.58 * k + 0.28 * car["minutes"],
        "bangkok": 35 + 6.5 * max(0, min(10, k) - 1) + 7 * max(0, k - 10),
        "kyoto": 500 + 100 * math.ceil(max(0, m - 1000) / 279),
    }[city]
    currency, tariff, url = RATES[city]
    return [round(total, 2), currency, tariff, url]


HEADERS = [
    "Attraction",
    "Walk metres",
    "Walk min",
    "Walk cost",
    "Drive metres",
    "Drive min",
    "Taxi estimate",
    "Currency",
    "Taxi basis",
    "Tariff source",
    "Transit planner",
    "Walking map",
    "Car map",
    "Route notes",
    "Map credits",
    "Licence",
    "Fix the map",
    "Route checked UTC",
]


def transport(t, x):
    if not t.get("activity") and not t.get("point"):
        return [""] * len(HEADERS)
    r = cached(t, x)
    walk, car = r.get("foot", {}), r.get("car", {})
    fare = estimate(t["city"], car, t.get("start", "")) if t["adults"] <= 4 else ["", "", "", ""]
    note = "One way. Daytime weekday per car, reference rates checked Dec 2026. Excludes traffic, waiting, tolls and extras. Confirm before travel."
    if not r:
        note = "Open planner to check route"
    elif max(car.get("snap", [0])) > 50 or max(walk.get("snap", [0])) > 50:
        note += f" Nearest mapped access offset up to {max(car.get('snap', [0]))} m by road and {max(walk.get('snap', [0]))} m on foot."
    return [
        t["activity"],
        walk.get("metres", ""),
        walk.get("minutes", ""),
        0 if walk else "",
        car.get("metres", ""),
        car.get("minutes", ""),
        *fare,
        maps(t, x, "transit"),
        maps(t, x, "walking"),
        maps(t, x, "driving"),
        note,
        ATTRIBUTION,
        CREDIT_URL,
        FIX_URL,
        walk.get("at", ""),
    ]
