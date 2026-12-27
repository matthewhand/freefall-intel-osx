"""Freefall's dedicated Chromium profile. Authentication is always manual."""

from pathlib import Path
from threading import local
from contextlib import contextmanager
from playwright.sync_api import sync_playwright

shared = local()
PROFILE = Path.home() / "Library/Application Support/Freefall/SheetsProfile"
HOME = "https://docs.google.com/spreadsheets/u/0/"


@contextmanager
def workspace():
    PROFILE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE),
            channel="chromium",
            headless=False,
            locale="en-AU",
            viewport={"width": 1380, "height": 950},
            timeout=150000,
            accept_downloads=False,
        )
        try:
            yield context
        finally:
            context.close()


def login():
    with workspace() as context:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(HOME, wait_until="domcontentloaded", timeout=120000)
        print("Google Sheets opened. Complete sign-in in Chromium.", flush=True)
        last = None
        while not page.is_closed():
            if (
                page.url.startswith("https://docs.google.com/spreadsheets/")
                and page.get_by_text("Blank spreadsheet", exact=True).count()
            ):
                print("Sheets ready", flush=True)
                return
            if page.url.startswith("https://accounts.google.com/") and last != "login":
                print("Waiting for Google login", flush=True)
                last = "login"
            page.wait_for_timeout(3000)


if __name__ == "__main__":
    login()
