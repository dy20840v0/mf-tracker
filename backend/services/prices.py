"""Price refresh and drop-detection services."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Any

from .. import db
from ..providers import get_provider
from . import login_alert, notifier


def month_dates(year: int, month: int, past_ok: bool = False) -> list[str]:
    last = calendar.monthrange(year, month)[1]
    today = date.today()
    out = []
    for day in range(1, last + 1):
        d = date(year, month, day)
        if past_ok or d >= today:
            out.append(d.isoformat())
    return out


def refresh_dates(origin: str, destination: str, dates: list[str],
                  cabin: str = "ECONOMY", provider_name: str | None = None,
                  on_progress=None) -> dict[str, Any]:
    provider = get_provider(provider_name)
    records = provider.fetch_range(origin, destination, dates, cabin,
                                   on_progress=on_progress)
    for rec in records:
        db.upsert_price(rec.to_dict())
    db.log_fetch(
        provider.name,
        "ok" if records else "empty",
        f"{origin}-{destination} {cabin}: {len(records)}/{len(dates)} dates",
    )
    return {
        "provider": provider.name,
        "requested": len(dates),
        "fetched": len(records),
        "prices": [r.to_dict() for r in records],
    }


def refresh_month(origin: str, destination: str, year: int, month: int,
                  cabin: str = "ECONOMY", provider_name: str | None = None) -> dict[str, Any]:
    return refresh_dates(origin, destination, month_dates(year, month), cabin, provider_name)


def refresh_tracked(provider_name: str | None = None) -> dict[str, Any]:
    tracks = db.list_tracks(enabled_only=True)
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for t in tracks:
        key = (t["origin"], t["destination"], t["cabin"])
        grouped.setdefault(key, []).append(t["flight_date"])
    total = 0
    fetched = 0
    errors = []
    for (origin, destination, cabin), dates in grouped.items():
        try:
            result = refresh_dates(origin, destination, dates, cabin, provider_name)
            total += result["requested"]
            fetched += result["fetched"]
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{origin}-{destination}: {exc}")
            db.log_fetch(provider_name or "auto", "error", str(exc))

    # 登录态过期时推送提醒（带冷却去重；恢复后自动重置）
    alert = login_alert.handle_local(errors)
    return {"requested": total, "fetched": fetched, "errors": errors,
            "login_alert": alert}


def check_drops(cooldown_hours: int = 6) -> list[dict[str, Any]]:
    """Compare tracked routes against current prices and send alerts on drops."""
    fired: list[dict[str, Any]] = []
    now_dt = datetime.now()
    for track in db.list_tracks(enabled_only=True):
        if not track.get("alert_on_drop"):
            continue
        price_row = db.get_price(track["origin"], track["destination"],
                                 track["flight_date"], track["cabin"])
        if not price_row:
            continue
        current = int(price_row["miles"])
        baseline = track.get("baseline_miles") or track.get("last_miles")
        lowest = track.get("lowest_miles")
        target = track.get("target_miles")

        # Initialise baseline on first observation
        if baseline is None:
            db.update_track(track["id"], {
                "baseline_miles": current, "lowest_miles": current, "last_miles": current,
            })
            continue

        is_new_low = lowest is None or current < lowest
        # Only alert on a target hit when the price just crossed the threshold,
        # otherwise a stable price below target would re-alert on every check.
        previous = track.get("last_miles")
        hit_target = target is not None and 0 < target >= current
        crossed_target = (
            hit_target and previous is not None and previous > target
        )
        if not (is_new_low or crossed_target):
            db.update_track(track["id"], {"last_miles": current})
            continue

        last_alert = track.get("last_alert_at")
        if last_alert:
            try:
                elapsed = now_dt - datetime.strptime(last_alert, "%Y-%m-%d %H:%M:%S")
                if elapsed.total_seconds() < cooldown_hours * 3600 and current >= (lowest or current):
                    continue
            except ValueError:
                pass

        old = baseline
        drop = old - current
        route = f"{track['origin']} → {track['destination']}"
        lines = [
            f"航线：**{route}**",
            f"日期：**{track['flight_date']}**",
            f"舱位：{track['cabin']}",
            f"原积分：**{old:,}**",
            f"现积分：**{current:,}**",
            f"降幅：**{drop:,}** 积分" if drop > 0 else "首次达到目标价",
        ]
        if target:
            lines.append(f"目标价：{target:,} 积分（{'已达成' if hit_target else '未达成'}）")
        lines.append(f"税费：约 ¥{float(price_row.get('taxes') or 0):.0f}")
        title = f"厦航积分票降价提醒 · {route}"
        results = notifier.notify(title, lines)
        channels = ",".join(k for k, v in results.items() if v.get("ok"))
        db.add_alert({
            "track_id": track["id"],
            "origin": track["origin"],
            "destination": track["destination"],
            "flight_date": track["flight_date"],
            "cabin": track["cabin"],
            "old_miles": old,
            "new_miles": current,
            "drop_miles": drop,
            "channels": channels,
            "message": title,
            "status": "sent" if channels else "failed",
        })
        db.update_track(track["id"], {
            "last_miles": current,
            "lowest_miles": min(lowest or current, current),
            "last_alert_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        })
        fired.append({"track_id": track["id"], "route": route, "old": old,
                      "new": current, "drop": drop, "channels": results})
    return fired
