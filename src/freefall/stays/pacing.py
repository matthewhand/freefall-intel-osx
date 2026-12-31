"""Space public listing visits. A challenge requires a human decision."""

import re
import time
from threading import Lock

_CHECK = re.compile(
    r"show us your human side|verify (?:that )?you(?:'re| are) (?:a )?human|"
    r"confirm (?:that )?you(?:'re| are) (?:a )?human|are you a robot\?|"
    r"unusual traffic from your|too many requests|we can.t tell if you.re a human or a bot|"
    r"complete the security check|press and hold to confirm|please solve the captcha",
    re.I,
)


class SitePaused(RuntimeError):
    pass


class Pacer:
    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.next_visit = {}
        self.paused = {}
        self.lock = Lock()

    def before(self, site):
        while True:
            with self.lock:
                if site in self.paused:
                    raise SitePaused(self.paused[site])
                delay = self.next_visit.get(site, 0) - self.clock()
                if delay <= 0:
                    self.next_visit[site] = self.clock() + (60 if site == "Expedia" else 20)
                    return
            self.sleep(delay)

    def check(self, site, text="", status=None):
        if status in (403, 429) or _CHECK.search(text[:2500]):
            cause = f"HTTP {status}" if status in (403, 429) else "human check"
            reason = f"{site} paused ({cause}). Check manually before starting a new session."
            with self.lock:
                self.paused[site] = reason
            raise SitePaused(reason)


pacer = Pacer()
