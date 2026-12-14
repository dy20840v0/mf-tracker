"""Playwright-based scraper for Xiamen Air award prices.

The airline site is a SPA behind a login. This provider keeps a persistent
browser profile so the user only has to sign in once. Two extraction paths
are supported:

1. Network-response sniffing (preferred): inspect JSON/XHR responses and look
   for objects that contain a flight date plus a miles/points field.
2. DOM text fallback: scan visible text for patterns like "升值 12,000 积分".

Both the search URL and the CSS selector can be configured in Settings.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import db
from .base import BaseProvider, PriceRecord

ROOT = Path(__file__).resolve().parent.parent.parent

# Xiamen Air shows "积分 8900 起" (label first); also tolerate "8900 积分".
PRICE_RE = re.compile(
    r"(?:积分|里程|points|miles)\s*[：:]?\s*([\d,]{4,9})|([\d,]{4,9})\s*(?:积分|里程|points|miles)",
    re.I,
)


def _price_matches(text: str) -> list[int]:
    out: list[int] = []
    for m in PRICE_RE.finditer(text or ""):
        raw = m.group(1) or m.group(2)
        if not raw:
            continue
        n = int(raw.replace(",", ""))
        if 3000 <= n <= 500000:
            out.append(n)
    return out
DATE_RE = re.compile(r"202\d[-/年]\d{1,2}[-/月]\d{1,2}")


def _login_window_running() -> bool:
    """Check whether the detached login-window helper is currently running."""
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$p = Get-CimInstance Win32_Process | Where-Object { "
        "$_.CommandLine -like '*_login_window.py*' }; "
        "if ($p) { 'YES' } else { 'NO' }"
    )
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True, text=True, timeout=12,
            creation_flags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "YES" in (r.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def _release_profile_locks(profile_name: str) -> None:
    """Kill leftover Edge/Chromium processes holding this project's browser profile.

    A previous scrape (or an unclosed login window) can leave Edge processes
    running that lock the persistent profile directory. When that happens the
    next launch silently falls back to a fresh temp profile with NO login
    state, which looks like "not logged in". Killing those stale processes
    before launch keeps the saved login usable. We match only processes whose
    command line references this project's profile directory name.
    """
    if not profile_name or profile_name in (".", "/", "temp"):
        return
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$needle = '" + profile_name.replace("'", "''") + "'; "
        "$procs = Get-CimInstance Win32_Process | Where-Object { "
        "($_.Name -eq 'msedge.exe' -or $_.Name -eq 'chrome.exe') "
        "-and $_.CommandLine -like ('*' + $needle + '*') }; "
        "foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        import subprocess
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True, timeout=15,
            creation_flags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:  # noqa: BLE001 - best effort cleanup
        pass


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        cleaned = re.sub(r"[^\d]", "", str(value))
        return int(cleaned) if cleaned else None
    except (ValueError, TypeError):
        return None


def _find_prices_in_json(obj: Any, target_date: str) -> list[int]:
    """Recursively walk a decoded JSON response looking for award prices."""
    found: list[int] = []
    if isinstance(obj, dict):
        text_blob = json.dumps(obj, ensure_ascii=False)[:4000]
        date_like = target_date in text_blob or target_date.replace("-", "") in text_blob
        for key, value in obj.items():
            lower = str(key).lower()
            if (
                date_like
                and any(t in lower for t in ("mile", "point", "award", "积分", "里程",
                                             "redeem", "loyalty"))
                and isinstance(value, (int, float, str))
            ):
                n = _to_int(value)
                if n and 3000 <= n <= 500000:
                    found.append(n)
            found.extend(_find_prices_in_json(value, target_date))
    elif isinstance(obj, list):
        for item in obj[:200]:
            found.extend(_find_prices_in_json(item, target_date))
    return found


def _calendar_prices_from_json(obj: Any) -> dict[str, int]:
    """Parse the real-time award-price calendar returned by the airline site.

    Example payload::

        {"result": {"calendarPrice": {
            "2026-12-04": {"amount": 25600, "supplementTxt": "25600"},
            "2026-12-07": {"amount": 4900, "isLowest": true}
        }}}

    This endpoint is authoritative for the monthly lowest award price.  The
    shopping endpoint and the flight-list DOM may still show cached prices
    (their cache key literally ends in ``-cache-sp``), so they are only a
    fallback when the calendar endpoint is unavailable.
    """
    out: dict[str, int] = {}
    if not isinstance(obj, dict):
        return out
    result = obj.get("result")
    if not isinstance(result, dict):
        return out
    calendar = result.get("calendarPrice")
    if not isinstance(calendar, dict):
        return out
    for date_str, value in calendar.items():
        if not re.match(r"^202\d-\d{2}-\d{2}$", str(date_str)):
            continue
        n = None
        if isinstance(value, dict):
            amount = value.get("amount")
            n = _to_int(amount)
            if not n or n <= 0:
                n = _to_int(value.get("supplementTxt"))
        else:
            n = _to_int(value)
        if n and 3000 <= n <= 500000:
            out[str(date_str)] = n
    return out


class PlaywrightScraper(BaseProvider):
    name = "playwright"

    def __init__(self) -> None:
        cfg = db.get_setting("scraper") or {}
        self.cfg = cfg
        self._pw = None
        self._context = None
        self._browser = None
        self.ci_mode = os.environ.get("XIAMEN_CI") == "1"
        if self.ci_mode:
            # CI 里没有本地数据库，查询 URL 模板从 Secret/环境变量注入。
            template = (os.environ.get("XIAMEN_SEARCH_URL") or "").strip()
            if template:
                self.cfg = {**self.cfg, "search_url_template": template}

    @staticmethod
    def _storage_state_path() -> Path:
        """CI 模式：把 Secret 中的 storage_state JSON 写到临时文件。"""
        encoded = (os.environ.get("XIAMEN_STORAGE_STATE") or "").strip()
        if not encoded:
            raise RuntimeError(
                "CI 模式缺少 XIAMEN_STORAGE_STATE：请把本地导出的登录态内容填入 "
                "GitHub Secret XIAMEN_STORAGE_STATE。"
            )
        try:
            raw = __import__("base64").b64decode(encoded)
            json.loads(raw)  # 校验是否为合法 JSON
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"XIAMEN_STORAGE_STATE 解码失败：{exc}") from exc
        path = Path(__import__("tempfile").gettempdir()) / "xiamen_storage_state.json"
        path.write_bytes(raw)
        return path

    def _launch(self, headless: bool | None = None):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("请先安装 Playwright：python -m pip install playwright") from exc

        # ---- CI 模式：无图形界面，用 bundled Chromium + 注入登录态 ----
        # GitHub Actions 是 Linux 临时容器：没有 Edge/Chrome 通道、没有登录窗口、
        # 没有需要清理的 Windows 进程。登录态由 Secret 里的 storage_state 提供。
        if self.ci_mode:
            state_path = self._storage_state_path()
            self._pw = sync_playwright().start()
            launch_kwargs = dict(
                headless=True,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            errors = []
            try:
                self._browser = self._pw.chromium.launch(**launch_kwargs)
                self._context = self._browser.new_context(
                    storage_state=str(state_path),
                    viewport={"width": 1440, "height": 900},
                    locale="zh-CN",
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"
                    ),
                )
                return self._context
            except Exception as exc:  # noqa: BLE001
                errors.append(f"chromium: {str(exc).split(chr(10))[0][:160]}")
                self._pw.stop()
                self._pw = None
                raise RuntimeError(
                    "CI 模式无法启动 Chromium。确认 workflow 已执行 "
                    "`python -m playwright install --with-deps chromium`。详情："
                    + " | ".join(errors)
                )

        profile = self.cfg.get("user_data_dir") or "browser_profile"
        profile_path = ROOT / profile
        profile_path.mkdir(parents=True, exist_ok=True)
        if headless is None:
            headless = bool(self.cfg.get("headless", True))
        kwargs = dict(
            user_data_dir=str(profile_path),
            headless=headless,
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled"],
        )
        # The login window and the scraper share ONE profile; only one browser
        # can hold it at a time. If the user is mid-login, tell them clearly
        # instead of falling back to a login-less temp profile (which looked
        # like a false "not logged in" error).
        if _login_window_running():
            raise RuntimeError(
                "检测到登录窗口仍开着，它占用了浏览器登录态。请先完成登录并"
                "关闭该浏览器窗口，再点击刷新。"
            )
        # No active login window: any leftover Edge processes are stale locks
        # from a previous scrape. Clear them so the saved login stays usable.
        _release_profile_locks(profile)

        self._pw = sync_playwright().start()
        # Try the SAME saved profile across bundled Chromium / Edge / Chrome.
        # Never fall back to a throwaway profile: without the login state the
        # airline redirects to the sign-in page and every date fails.
        errors = []
        for extra in [{}, {"channel": "msedge"}, {"channel": "chrome"}]:
            attempt_kwargs = {**kwargs, **extra}
            try:
                self._context = self._pw.chromium.launch_persistent_context(**attempt_kwargs)
                return self._context
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{extra.get('channel', 'bundled')}: {str(exc).split(chr(10))[0][:120]}")
                continue
        self._pw.stop()
        self._pw = None
        raise RuntimeError(
            "无法启动浏览器登录态（可能被残留进程占用）。请关闭所有厦航相关"
            "浏览器窗口后重试，或到设置里重新登录。详情：" + " | ".join(errors[:3])
        )

    def open_login(self) -> str:
        """Open the airline site in a separate process so the user can sign in.

        The browser window stays open until the user closes it. Running it in a
        detached subprocess keeps the Flask request short and avoids blocking.
        """
        import subprocess
        import sys

        cfg = dict(self.cfg)
        cfg["headless"] = False
        script = ROOT / "backend" / "_login_window.py"
        cmd = [sys.executable, str(script), __import__("json").dumps(cfg, ensure_ascii=False)]
        # DETACHED_PROCESS keeps the browser alive after the Flask request ends.
        creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(cmd, cwd=str(ROOT), creationflags=creation_flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return "登录窗口已打开，请在浏览器中完成后关闭窗口即可。"

    def close(self) -> None:
        try:
            if self._context:
                self._context.close()
        finally:
            try:
                if self._browser:
                    self._browser.close()
            finally:
                if self._pw:
                    self._pw.stop()
                self._context = None
                self._browser = None
                self._pw = None

    def _template(self) -> str:
        template = (self.cfg.get("search_url_template") or "").strip()
        if not template:
            raise RuntimeError(
                "未配置厦航查询 URL 模板。请在「设置 → 数据源」中填写，"
                "支持 {origin} {destination} {date} 占位符。"
            )
        return template

    def _is_login_page(self, page) -> bool:
        """Detect the White Crane Club login redirect (no award data without login)."""
        try:
            url = page.url.lower()
            if "login" in url or "passport" in url:
                return True
            title = (page.title() or "").lower()
            if "登录" in title or "login" in title:
                return True
            text = page.locator("body").inner_text()[:800]
            return ("会员登录" in text and "登录" in text[:200]
                    and "积分" not in text)
        except Exception:  # noqa: BLE001
            return False

    def _collect_from_page(self, page, captured: list[int], flight_date: str,
                           selector: str, allow_body: bool = True) -> None:
        """Extract award prices from the flight list into ``captured``.

        Xiamen Air renders flight prices as ``.price-num`` elements containing
        "积分 8900 起". Prefer those; fall back to the user selector.  Full-page
        text is a last resort and is disabled for detail pages, because the
        price-calendar strip there shows neighbouring dates' prices which
        would be mistaken for this date's price.
        """
        for el in page.locator(".price-num").all()[:30]:
            captured.extend(_price_matches(el.inner_text()))
        if not captured and selector:
            for el in page.locator(selector).all()[:30]:
                captured.extend(_price_matches(el.inner_text()))
        if not captured and allow_body:
            captured.extend(_price_matches(page.locator("body").inner_text()[:40000]))

    def _make_record(self, origin: str, destination: str, flight_date: str,
                     cabin: str, miles: int) -> PriceRecord:
        return PriceRecord(
            origin=origin, destination=destination, flight_date=flight_date,
            miles=miles, cabin=cabin.upper(), taxes=0.0, source="playwright",
            fetched_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    def fetch(self, origin: str, destination: str, flight_date: str,
              cabin: str = "ECONOMY") -> PriceRecord | None:
        results = self.fetch_range(origin, destination, [flight_date], cabin)
        return results[0] if results else None

    def fetch_range(self, origin: str, destination: str, dates: list[str],
                    cabin: str = "ECONOMY", on_progress=None) -> list[PriceRecord]:
        """Fetch all dates in ONE browser session.

        The airline's ``priceCalendar`` endpoint returns the whole month's
        award prices at once and is the authoritative (non-cached) source.
        The flight-list DOM and ``shopping`` endpoint can still contain stale
        cached prices, so they are used only as a fallback.

        Launching a browser per date made a 30-day refresh take 7+ minutes;
        here the browser is launched once and reused for every date.
        """
        template = self._template()
        total = len(dates)
        ctx = self._launch()
        results: list[PriceRecord] = []
        captured: list[int] = []
        calendar_prices: dict[str, int] = {}
        calendar_calls = [0]
        current_date = [""]

        def on_response(response):
            try:
                if "json" not in response.headers.get("content-type", ""):
                    return
                data = response.json()
            except Exception:  # noqa: BLE001
                return
            if "priceCalendar" in response.url:
                calendar_calls[0] += 1
                calendar_prices.update(_calendar_prices_from_json(data))
            elif current_date[0]:
                captured.extend(_find_prices_in_json(data, current_date[0]))

        selector = (self.cfg.get("price_selector") or "").strip()

        def fallback_detail(flight_date: str) -> None:
            """Verify a single date from its detail page when calendar has no price.

            The price-calendar endpoint sometimes omits a date that actually
            has award seats (e.g. FOC-BKK 2026-12-08 showed "--" in the
            calendar but 4000 miles in the flight list).  Loading that date's
            detail page reveals the real price.  We disable the full-body text
            fallback here so neighbouring dates' calendar prices are not
            mistaken for this date's price.
            """
            captured.clear()
            current_date[0] = flight_date
            url = template.format(origin=origin, destination=destination,
                                  date=flight_date, cabin=cabin)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500)
                self._collect_from_page(page, captured, flight_date, selector,
                                        allow_body=False)
                if captured:
                    results.append(self._make_record(
                        origin, destination, flight_date, cabin, min(captured)))
            except Exception as exc:  # noqa: BLE001
                print(f"[playwright] {flight_date} failed: {exc}")

        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.on("response", on_response)

            # Probe the first date: if the site redirects to a login page,
            # fail fast instead of waiting 30+ times with no result.
            first_url = template.format(origin=origin, destination=destination,
                                        date=dates[0] if dates else "", cabin=cabin)
            page.goto(first_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            if self._is_login_page(page):
                raise RuntimeError(
                    "厦航要求先登录才能查询积分票。请到「设置 → 数据源」点击"
                    "「打开登录窗口」，在新弹出的浏览器中登录后关闭窗口，再重试刷新。"
                )
            current_date[0] = dates[0] if dates else ""

            # The site issues two calendar calls: a narrow one first, then the
            # full-month one after the calendar widget renders. Wait for both.
            for _ in range(48):
                if calendar_calls[0] >= 2:
                    break
                page.wait_for_timeout(250)

            if calendar_prices:
                cal_dates = sorted(calendar_prices)
                lo, hi = cal_dates[0], cal_dates[-1]
                for idx, flight_date in enumerate(dates, start=1):
                    if flight_date in calendar_prices:
                        # Calendar price is the authoritative (non-cached) value.
                        results.append(self._make_record(
                            origin, destination, flight_date, cabin,
                            calendar_prices[flight_date]))
                    elif lo <= flight_date <= hi:
                        # Calendar omitted a date inside its range. It may still
                        # have award seats (calendar "--" but detail page shows
                        # a price), so verify the detail page before concluding
                        # the date is empty.
                        fallback_detail(flight_date)
                    else:
                        # Outside the endpoint's range: query its detail page.
                        fallback_detail(flight_date)
                    if on_progress:
                        on_progress(idx, total, flight_date, len(results))
            else:
                # Calendar endpoint unavailable: fall back to the old per-date path.
                self._collect_from_page(page, captured, current_date[0], selector)
                if captured:
                    results.append(self._make_record(
                        origin, destination, dates[0], cabin, min(captured)))
                if on_progress and dates:
                    on_progress(1, total, dates[0], len(results))
                for idx, flight_date in enumerate(dates[1:], start=2):
                    fallback_detail(flight_date)
                    if on_progress:
                        on_progress(idx, total, flight_date, len(results))
        finally:
            self.close()
        return results
