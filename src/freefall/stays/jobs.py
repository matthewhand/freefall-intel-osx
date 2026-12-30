"""Foreground browser work on an isolated thread. No desktop input or checkout."""

import threading
from contextlib import nullcontext

from .browser import browser, gallery, search, urls
from .records import authorized, enrich, save, now
from .live import workspace, shared
from .sheets import Mirror
from .vision import scan
from .pacing import SitePaused


def session(t):
    active = getattr(shared, "context", None)
    if active is not None:
        if t["sample"]:
            from .sample import DemoPages

            return nullcontext(DemoPages(active))
        return nullcontext(active)
    return workspace() if t.get("live") and not t["sample"] else browser(sample=t["sample"], visible=not t["sample"])


def push(t, context, mirror=None):
    save(t)
    if not t.get("live") or t["sample"] or not t["offers"] or t.get("syncError"):
        return None
    try:
        mirror = mirror or Mirror(context, t)
        mirror.sync(t)
        t["synced"] = now()
    except Exception as e:
        t["syncError"] = f"Sheet sync paused ({type(e).__name__}). Local results saved. Check login, then retry sync."
    save(t)
    return mirror


def sync_now(t):
    if t["sample"]:
        raise ValueError("Cannot sync an offline demo")
    t.pop("syncError", None)
    with session(t) as context:
        push(t, context)


def find(t):
    try:
        with session(t) as context:
            for site, url in urls(t).items():
                if t["sample"] and site != "Booking.com":
                    continue
                try:
                    items = search(context, t, site, url)
                    t["offers"].extend(enrich(x) for x in items)
                    t["sources"][site] = f"{sum(bool(x['total']) for x in items)} advertised prices"
                except SitePaused as exc:
                    t["sources"][site] = str(exc)
                except Exception as exc:
                    t["sources"][site] = f"No verified prices ({type(exc).__name__}). Check search link."
                save(t)
            t["offers"].sort(key=lambda x: x.get("total") or float("inf"))
            push(t, context)
    finally:
        t["stage"] = "prices"
        save(t)


def investigate(t, stop: threading.Event):
    try:
        with session(t) as context:
            t.pop("syncError", None)
            mirror = push(t, context)
            for i, x in enumerate(t["offers"]):
                if stop.is_set():
                    return
                if not authorized(t, i) or x["status"] != "Queued":
                    continue
                x["status"] = "Opening gallery"
                save(t)
                try:
                    if not x["photos"]:
                        page = context.new_page()
                        try:
                            gallery(page, x, sample=t["sample"])
                        finally:
                            page.close()
                    if stop.is_set():
                        return
                    if t.get("routing") and not t.get("routeError"):
                        from .routes import calculate

                        try:
                            calculate(t, x)
                        except Exception as exc:
                            t["routeError"] = type(exc).__name__ + " from routing. Check map links instead."
                    x["status"] = "Inspecting"
                    push(t, context, mirror)
                    if t["sample"]:
                        from .sample import demo

                        demo(x)
                    else:

                        def checkpoint(x=x):
                            x["reviewed_at"] = now()
                            push(t, context, mirror)
                            if stop.is_set():
                                raise InterruptedError()

                        scan(x, checkpoint)
                except SitePaused as exc:
                    x["status"] = str(exc)
                    stop.set()
                except InterruptedError:
                    return
                except Exception as exc:
                    x["status"] = "Retry needed (" + type(exc).__name__ + ")"
                push(t, context, mirror)
    finally:
        t["stage"] = "paused" if stop.is_set() else "reviewed"
        save(t)
