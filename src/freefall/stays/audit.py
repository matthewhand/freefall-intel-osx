"""Private, append-only record of photo requests and returned answer text."""

import json
import os
import time
import uuid
from .records import ROOT, now


class Audit:
    def __init__(self, item, records, root=ROOT):
        self.item = item
        self.photos = records
        self.id = uuid.uuid4().hex
        self.root = root
        self.requests = []

    def log(self, event, **details):
        directory = self.root / "Audit"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / "muse.jsonl"
        entry = dict(
            at=now(),
            event=event,
            batch=self.id,
            listing=self.item.get("url"),
            name=self.item.get("name"),
            room=self.item.get("room"),
            **details,
        )
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def begin(self, prompt, model, indices, width, height, sha, effort=None):
        request = uuid.uuid4().hex
        self.requests.append(request)
        self.log(
            "prompt",
            request=request,
            prompt=prompt,
            model=model,
            effort=effort,
            width=width,
            height=height,
            image_sha256=sha,
            photos=[{k: self.photos[i].get(k) for k in ("number", "url", "scope", "digest")} for i in indices],
        )
        return request, time.monotonic()

    def finish(self, call, text, error, truncated):
        request, start = call
        self.log(
            "response",
            request=request,
            response=text,
            error=error,
            truncated=truncated,
            seconds=round(time.monotonic() - start, 2),
        )

    def results(self):
        self.log(
            "verdict",
            requests=self.requests,
            photos=[{k: p.get(k) for k in ("number", "url", "scope", "result", "evidence")} for p in self.photos],
        )


def for_trip(t, root=ROOT):
    """Return only calls attached to this trip's saved offers."""
    allowed = {x["url"] for x in t["offers"]}
    file = root / "Audit" / "muse.jsonl"
    if t["sample"] or not file.exists():
        return []
    entries = []
    with file.open() as stream:
        for line in stream:
            if not line.endswith("\n"):
                continue
            event = json.loads(line)
            if event.get("listing") in allowed and event["at"] >= t["created"]:
                entries.append(event)
    return entries
