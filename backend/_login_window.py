"""Standalone helper: open a headed browser for the user to sign in.

Launched as a detached process by PlaywrightScraper.open_login(). The browser
window stays open until the user closes it, so the login session is written
into the persistent profile directory.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.providers.playwright_scraper import PlaywrightScraper  # noqa: E402


def main() -> None:
    cfg = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    scraper = PlaywrightScraper()
    scraper.cfg.update(cfg)
    scraper.cfg["headless"] = False
    ctx = scraper._launch(headless=False)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(cfg.get("login_url") or "https://www.xiamenair.com/zh-cn/",
              wait_until="domcontentloaded", timeout=60000)
    try:
        # Poll until the user closes the browser window (page becomes closed).
        # A short sleep avoids busy-waiting; the persistent profile is flushed
        # to disk when close() runs.
        import time
        while True:
            try:
                if page.is_closed():
                    break
                if not ctx.pages:
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(1)
    finally:
        scraper.close()


if __name__ == "__main__":
    main()
