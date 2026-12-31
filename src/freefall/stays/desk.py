"""Local-only accommodation research. One job at a time per process."""

import json
import re
import secrets
import socketserver
import threading
from queue import Empty, Queue
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .export import table
from .sheets import url_for
from .routes import transport
from .records import ROOT, amenity, listed, approve, band, km, save, stats, trip

_lock = threading.Lock()
_server = None
_pending = None
_active = None
_stop = threading.Event()


def read(key):
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("Invalid trip")
    return json.loads((ROOT / (key + ".json")).read_text())


def view(key):
    from .browser import urls

    t = read(key)
    t["sheetURL"] = url_for(key)
    t["links"] = {} if t["sample"] else urls(t)
    t["band"] = band(t)
    t["table"] = table(t)
    for x in t["offers"]:
        verdict, seen, total, matches = stats(x)
        x.update(
            amenity=amenity(x),
            listed=listed(x),
            verdict=verdict,
            seenCount=seen,
            found=total,
            matches=matches,
            km=km(x.get("point"), t["point"]),
            route=transport(t, x),
        )
    if t["stage"] in ("review", "search") and _active != key:
        t["stage"] = "paused"
    return t


def run(t, job):
    global _active
    try:
        job(t)
    except Exception as exc:
        if t["stage"] in ("search", "review"):
            t["stage"] = "paused"
        t["error"] = (
            str(exc)
            if isinstance(exc, ValueError)
            else type(exc).__name__ + " while running job. Check setup and retry."
        )
        save(t)
    finally:
        with _lock:
            _active = None


def action(d):
    global _active
    from .jobs import find, investigate, sync_now

    cmd = d["action"]
    key = d.get("id", "")
    if cmd == "audit":
        from .audit import for_trip

        return {"entries": for_trip(read(key))}
    if cmd == "get":
        history = []
        for path in sorted(ROOT.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
            item = read(path.stem)
            history.append([path.stem, ("Demo " if item["sample"] else "") + item["city"] + " / " + item["start"]])
        return dict(history=history, active=_active, trip=view(key) if key else None)
    if cmd == "stop" and key and key == _active:
        _stop.set()
        return {}
    if _active:
        raise ValueError("Wait for the current job to finish.")
    if cmd == "search":
        t = trip(**d["form"])
        if t["sample"]:
            t["currency"] = "AUD"
        job = find
    else:
        t = read(key)
        if t["stage"] in ("review", "search"):
            t["stage"] = "paused"
        if cmd == "approve":
            approve(t, float(d["low"]), float(d["high"]), d["ids"])

            def job(t):
                investigate(t, _stop)
        elif cmd == "sync":
            t["live"] = True
            job = sync_now
        else:
            raise ValueError("Unknown action")
    _stop.clear()
    t.pop("error", None)
    save(t)
    _active = t["id"]
    if _pending is not None:
        _pending.put((t, job))
    else:
        threading.Thread(target=run, args=(t, job), daemon=True).start()
    return dict(id=t["id"])


class DeskServer(ThreadingHTTPServer):
    """Bind directly to loopback without a reverse DNS lookup on macOS."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind="application/json", code=200):
        if kind == "application/json":
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path != "/":
            return self.send_error(404)
        self.reply(Path(__file__).with_name("desk.html").read_bytes(), "text/html")

    def do_POST(self):
        if (
            self.path != "/"
            or self.headers.get("Host") != self.server.host
            or self.headers.get("Origin") != "http://" + self.server.host
            or self.headers.get("X-Freefall") != self.server.token
        ):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= 16384:
                raise ValueError("Invalid request size")
            d = json.loads(self.rfile.read(size))
            with _lock:
                result = action(d)
        except ImportError:
            return self.reply(dict(error="Install the stays extra and Chromium. See README."), code=400)
        except (ValueError, KeyError, TypeError, FileNotFoundError) as exc:
            return self.reply(dict(error=str(exc)), code=400)
        self.reply(result)


def launch():
    global _server
    with _lock:
        if _server is None:
            _server = DeskServer(("127.0.0.1", 0), Handler)
            _server.host = f"127.0.0.1:{_server.server_port}"
            _server.token = secrets.token_urlsafe(24)
            threading.Thread(target=_server.serve_forever, daemon=True).start()
        return f"http://{_server.host}/#{_server.token}"


def main(args):
    """Keep the CLI dashboard and its live tasks on the same Chromium thread."""
    global _pending
    url = launch()
    try:
        if args.no_open:
            print(url, flush=True)
            threading.Event().wait()
            return
        from .live import workspace, shared

        with workspace() as context:
            _pending = Queue()
            shared.context = context
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(url)
            while not page.is_closed():
                try:
                    task = _pending.get_nowait()
                except Empty:
                    page.wait_for_timeout(300)
                    continue
                run(*task)
                if not page.is_closed():
                    page.bring_to_front()
    except KeyboardInterrupt:
        pass
    finally:
        _pending = None
        if "shared" in locals():
            shared.context = None
        _server.shutdown()
