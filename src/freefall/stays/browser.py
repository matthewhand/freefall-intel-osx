"""Public search pages only. No logins, purchases or challenge bypass."""

import re
from contextlib import contextmanager
from urllib.parse import quote, urlencode, urlsplit

from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

from .pacing import pacer

SITES = {
    "Booking.com": (
        "booking.com",
        '[data-testid="property-card"]',
        'a[href*="/hotel/"]',
        '[data-testid="title"]',
        '[data-testid="price-and-discounted-price"]',
    ),
    "Airbnb": (
        "airbnb.com",
        '[data-testid="card-container"], [itemprop="itemListElement"]',
        'a[href*="/rooms/"]',
        '[data-testid="listing-card-title"], [id^="title_"]',
        '[data-testid="price-availability-row"]',
    ),
}


def urls(t):
    city, start, end, n, money = (t[k] for k in ("city", "start", "end", "adults", "currency"))
    return {
        "Booking.com": "https://www.booking.com/searchresults.en-gb.html?"
        + urlencode(
            dict(
                ss=city,
                checkin=start,
                checkout=end,
                group_adults=n,
                no_rooms=1,
                group_children=0,
                selected_currency=money,
            )
        ),
        "Airbnb": f"https://www.airbnb.com/s/{quote(city, safe='')}/homes?"
        + urlencode(dict(checkin=start, checkout=end, adults=n, currency=money, locale="en")),
    }


def safe(site, url):
    u = urlsplit(url)
    domains = [SITES[site][0]]
    if site == "Airbnb":
        domains.append("airbnb.com.au")
    return u.scheme == "https" and any(u.hostname in {d, "www." + d} for d in domains)


def price(text, site, currency):
    # Never infer a nightly/total basis from a bare Airbnb amount.
    pattern = (
        r"(?<![A-Za-z])(?:"
        + currency
        + r"\s*\$?|"
        + {
            "AUD": r"AU\$|A\$",
            "USD": r"US\$",
            "GBP": "£",
            "EUR": "€",
            "NZD": r"NZ\$",
        }[currency]
        + r")\s*([0-9][0-9,]*(?:\.\d{1,2})?)"
    )
    hits = list(re.finditer(pattern, text, re.I))
    if not hits:
        return None
    for hit in reversed(hits):
        after = text[hit.end() :][:38].lower().strip()
        if re.match(r"(?:per |/\s*|a )?night\b|/\s*stay per night", after):
            continue
        if site == "Booking.com" or re.match(r"(?:total|for \d+ nights?|for your stay)", after):
            return float(hit[1].replace(",", ""))
    return None


@contextmanager
def browser(sample=False, visible=False):
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chromium", headless=not visible, timeout=150000)
        try:
            c = b.new_context(
                locale="en-GB", viewport={"width": 1360, "height": 950}, accept_downloads=False, service_workers="block"
            )
            c.set_default_timeout(12000)
            if sample:
                from .sample import serve

                c.route("**/*", serve)
            yield c
        finally:
            b.close()


def check_page(page, site):
    try:
        text = page.locator("body").inner_text(timeout=3500)
    except BrowserTimeout:
        return
    pacer.check(site, text)


def visit(page, site, url, *, sample=False):
    if not safe(site, url):
        raise ValueError("Unexpected listing domain")
    if not sample:
        pacer.before(site)
    response = page.goto(url, wait_until="domcontentloaded", timeout=90000)
    if not sample:
        pacer.check(site, status=response.status if response else None)
        check_page(page, site)
    if not safe(site, page.url):
        raise ValueError("Site redirected to a different domain")


def search(context, trip, site, url):
    page = context.new_page()
    try:
        visit(page, site, url, sample=trip["sample"])
        _, card, link, title, amount = SITES[site]
        page.locator(card).first.wait_for(state="attached", timeout=75000)
        if site == "Airbnb":
            page.locator('a[href*="/rooms/"]').first.wait_for(state="attached", timeout=65000)
        rows = {}
        for _ in range(8):
            found = page.locator(card).evaluate_all(
                """(cards,[link,title,amount])=>cards.map(c=>{
              const a=c.querySelector(link), get=q=>c.querySelector(q)?.innerText?.trim();
              return {url:a?.href,name:get(title)||a?.getAttribute('aria-label'),quote:get(amount),
              detail:c.innerText?.trim(),distance:get('[data-testid="distance"]')};
            })""",
                [link, title, amount],
            )
            for item in found:
                href = item["url"] if item.get("url") else ""
                if not safe(site, href) or not (item.get("name") or item.get("detail")):
                    continue
                base = urlsplit(href)
                path = base.path
                if not re.match(r"^/(?:hotel/[^/]+/[^/]+|rooms/\d+)", path):
                    continue
                # Keep dates and guests but strip tracking and session tokens.
                params = dict(checkin=trip["start"], checkout=trip["end"])
                if site == "Airbnb":
                    params.update(adults=trip["adults"], currency=trip["currency"])
                else:
                    params.update(group_adults=trip["adults"], no_rooms=1, selected_currency=trip["currency"])
                href = f"https://{base.hostname}{path}?" + urlencode(params)
                detail = (item.get("detail") or "")[:1200]
                raw = item.get("quote") or ""
                total = price(raw or (detail if site == "Airbnb" else ""), site, trip["currency"])
                if not total and site == "Airbnb":
                    total = price(detail, site, trip["currency"])
                if re.search(r"unavailable|sold out|not available", detail, re.I):
                    continue
                rows[path] = dict(
                    site=site,
                    name=(item.get("name") or item["detail"].splitlines()[0])[:180],
                    url=href,
                    total=total,
                    quote=raw[:200],
                    detail=detail,
                    distance=item.get("distance") or "",
                    photos=[],
                    status="Awaiting approval",
                )
                if len(rows) >= trip["limit"]:
                    break
            if len(rows) >= trip["limit"] or trip["sample"]:
                break
            page.mouse.wheel(0, 1600)
            page.wait_for_timeout(900)
        if not rows:
            raise ValueError("No usable cards. Check the search link for a changed layout or a challenge.")
        return list(rows.values())
    except BrowserTimeout:
        if not trip["sample"]:
            check_page(page, site)
        raise
    finally:
        page.close()


def valid_image(src):
    u = urlsplit(src)
    return (
        u.scheme == "https"
        and (u.hostname or "").endswith((".bstatic.com", ".muscache.com"))
        and bool(re.search(r"/(?:images/hotel|pictures)/", u.path))
    )


def gallery(page, item, *, sample=False):
    try:
        _gallery(page, item, sample)
    except BrowserTimeout:
        if not sample:
            check_page(page, item["site"])
        raise


def _gallery(page, item, sample):
    from .records import coordinates

    site = item["site"]
    visit(page, site, item["url"], sample=sample)
    photos = {}

    def add(src, scope):
        if src and valid_image(src) and "/square60/" not in src:
            key = urlsplit(src).path.split("/")[-1]
            photos.setdefault(key, dict(url=src, number=len(photos) + 1, scope=scope))

    if site == "Booking.com":
        grid = page.locator(".hp-gallery-grid img")
        grid.first.wait_for(timeout=65000)
        page.wait_for_timeout(3500)
        geo = page.locator("[data-atlas-latlng]")
        if geo.count():
            try:
                item["point"] = coordinates(geo.first.get_attribute("data-atlas-latlng") or "")
            except ValueError:
                pass
        overview = grid.evaluate_all("els=>els.map(e=>e.currentSrc||e.src)")
        links = page.locator("tr[data-block-id] .hprt-roomtype-link")
        item["scope"] = "Property overview"
        for i, name in enumerate(links.all_inner_texts()):
            if " ".join(name.lower().split()) != " ".join(item.get("room", "").lower().split()):
                continue
            try:
                links.nth(i).click(timeout=9000)
                buttons = page.locator('[aria-label^="Photo of"]')
                buttons.first.wait_for(state="attached", timeout=12000)
                item["amenities"] = buttons.first.evaluate(
                    "e=>e.parentNode.parentNode.parentNode.innerText.slice(0,3500)"
                )
                for button in buttons.all():
                    button.click(timeout=4000)
                    page.wait_for_timeout(450)
                    src = button.evaluate("""e=>{
                      const thumb=e.querySelector('img')?.src.split('?')[0].split('/').pop();
                      const r=e.closest('[role=dialog]')||e.parentNode.parentNode.parentNode;
                      const urls=[...r.querySelectorAll('img')].map(i=>i.currentSrc||i.src)
                        .concat([...r.querySelectorAll('[style]')].map(i=>i.style.backgroundImage.slice(5,-2)));
                      return urls.find(u=>thumb && u.includes('/'+thumb) && !u.includes('square60'));
                    }""")
                    add(src, "Quoted room")
                if photos:
                    item["scope"] = "Quoted room + property overview"
            except Exception:
                item["note"] = "Room gallery incomplete"
            break
        for src in overview:
            add(src, "Property")
    else:
        page.locator('main img[src*="/pictures/"]').first.wait_for(timeout=40000)
        try:
            page.get_by_role("button", name="Show all photos").first.click(timeout=6000)
        except Exception:
            item["note"] = "Overview only"
        for _ in range(12):
            page.wait_for_timeout(700)
            for src in page.locator('[role=dialog] img, [data-section-id*="PHOTO"] img').evaluate_all(
                "els=>els.map(e=>e.currentSrc||e.src)"
            ):
                add(src, "Property")
            page.mouse.wheel(0, 800)
    if not safe(site, page.url) or not photos:
        raise ValueError("No usable gallery photos")
    item["photos"] = list(photos.values())
