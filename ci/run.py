"""GitHub Actions 无界面入口：采集 → 降价检测 → 推送 → 导出静态数据。

运行方式（在仓库根目录）：
    python -m ci.run

所需环境变量（GitHub Secrets）：
    XIAMEN_CI=1
    XIAMEN_SEARCH_URL       厦航查询 URL 模板（含 {origin} {destination} {date} 占位符）
    XIAMEN_STORAGE_STATE    本地导出的登录态 JSON（base64 后填入）
    XIAMEN_TRACKS           跟踪项 JSON 数组
    XIAMEN_NOTIFIERS        通知配置 JSON（可选，不填则不推送）
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ci import state  # noqa: E402
from backend.services import login_alert, notifier  # noqa: E402


def _dispatch(notifiers: dict, title: str, lines: list[str]) -> dict:
    """复用通知发送器，但配置来自 CI Secret 而非本地数据库。"""
    results: dict = {}
    for name, cfg in (notifiers or {}).items():
        sender = notifier.SENDERS.get(name)
        if not isinstance(cfg, dict) or not cfg.get("enabled") or not sender:
            continue
        try:
            ok, detail = sender(cfg, title, lines)
            results[name] = {"ok": ok, "detail": detail}
        except Exception as exc:  # noqa: BLE001
            results[name] = {"ok": False, "detail": str(exc)}
    return results


def collect(config: dict, prev_state: dict) -> tuple[dict, list[str]]:
    """按 航线+舱位 分组采集，返回（跟踪项快照, 错误列表）。"""
    from backend.providers.playwright_scraper import PlaywrightScraper

    tracks = config["tracks"]
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for t in tracks:
        key = (t["origin"], t["destination"], t["cabin"])
        grouped.setdefault(key, []).append(t["flight_date"])

    prev_tracks = prev_state.get("tracks", {})
    results: dict[str, dict] = {}
    errors: list[str] = []

    scraper = PlaywrightScraper()
    for (origin, destination, cabin), dates in grouped.items():
        try:
            records = scraper.fetch_range(origin, destination, sorted(set(dates)), cabin)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{origin}-{destination}: {exc}")
            continue
        for rec in records:
            results[f"{origin}-{destination}-{rec.flight_date}-{cabin}"] = {
                "origin": origin, "destination": destination,
                "flight_date": rec.flight_date, "cabin": cabin,
                "miles": rec.miles, "taxes": rec.taxes, "source": rec.source,
                "fetched_at": rec.fetched_at,
            }

    # 合并：保留上次的价格用于对比，写入本次抓取结果
    merged: dict[str, dict] = {}
    for t in tracks:
        key = state.track_key(t)
        fresh = results.get(key)
        old = prev_tracks.get(key, {})
        entry = dict(old)
        entry.update({
            "origin": t["origin"], "destination": t["destination"],
            "flight_date": t["flight_date"], "cabin": t["cabin"],
            "target_miles": t.get("target_miles"),
            "enabled": True,
        })
        if fresh:
            entry.update(fresh)
        history = entry.get("history", [])
        if fresh:
            history = history + [{"t": fresh["fetched_at"], "miles": fresh["miles"]}]
            entry["history"] = history[-60:]
        merged[key] = entry
    return merged, errors


def detect_drops(config: dict, snapshot: dict, notifiers: dict) -> list[dict]:
    """对比上次价格，检测降价 / 达到目标价，推送并返回提醒记录。"""
    from datetime import datetime

    fired: list[dict] = []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cooldown_hours = 6

    for t in config["tracks"]:
        if not t.get("alert_on_drop", True):
            continue
        key = state.track_key(t)
        entry = snapshot.get(key, {})
        current = entry.get("miles")
        if not current:
            continue
        current = int(current)
        baseline = entry.get("baseline_miles") or entry.get("last_miles")
        lowest = entry.get("lowest_miles")
        target = entry.get("target_miles")

        # 首次观测：初始化基线，不推送
        if baseline is None:
            entry["baseline_miles"] = current
            entry["lowest_miles"] = current
            entry["last_miles"] = current
            continue

        is_new_low = lowest is None or current < int(lowest)
        hit_target = target is not None and 0 < int(target) >= current
        previous = entry.get("last_miles")
        crossed = hit_target and previous is not None and int(previous) > int(target)
        if not (is_new_low or crossed):
            entry["last_miles"] = current
            continue

        last_alert = entry.get("last_alert_at")
        if last_alert:
            try:
                elapsed = datetime.now() - datetime.strptime(last_alert, "%Y-%m-%d %H:%M:%S")
                if elapsed.total_seconds() < cooldown_hours * 3600 and current >= int(lowest or current):
                    continue
            except ValueError:
                pass

        old = int(baseline)
        drop = old - current
        route = f"{t['origin']} → {t['destination']}"
        lines = [
            f"航线：**{route}**",
            f"日期：**{t['flight_date']}**",
            f"舱位：{t['cabin']}",
            f"原积分：**{old:,}**",
            f"现积分：**{current:,}**",
            f"降幅：**{drop:,}** 积分" if drop > 0 else "首次达到目标价",
        ]
        if target:
            lines.append(f"目标价：{int(target):,} 积分（{'已达成' if hit_target else '未达成'}）")
        results = _dispatch(notifiers, f"厦航积分票降价提醒 · {route}", lines)
        channels = ",".join(k for k, v in results.items() if v.get("ok"))

        fired.append({
            "route": route, "flight_date": t["flight_date"],
            "old_miles": old, "new_miles": current, "drop_miles": drop,
            "channels": channels, "created_at": now,
        })
        entry.update({
            "last_miles": current,
            "lowest_miles": min(int(lowest or current), current),
            "last_alert_at": now,
        })
        # 旧状态里的 alerts 由调用方统一合并
        snapshot[key] = entry
    return fired


def main() -> int:
    print("[ci] 读取配置…")
    config = state.load_config()
    prev = state.load_state()

    print(f"[ci] 采集 {len(config['tracks'])} 个跟踪项…")
    snapshot, errors = collect(config, prev)
    for err in errors:
        print(f"[ci] ERROR {err}")

    # 登录态过期检测：状态随 data.json 在 gh-pages 上持久化，带冷却去重
    prev_login = prev.get("login_alert_state")
    should_alert, login_state, login_errs = login_alert.decide(
        prev_login, errors, cooldown_hours=24)
    if should_alert:
        title, lines = login_alert.build_message("ci", login_errs)
        results = _dispatch(config["notifiers"], title, lines)
        channels = ",".join(k for k, v in results.items() if v.get("ok"))
        print(f"[ci] 已推送登录态过期提醒，渠道:{channels or '无'}")
    if login_errs:
        print(f"[ci] 登录态异常（{len(login_errs)} 条）")

    print("[ci] 检测降价…")
    fired = detect_drops(config, snapshot, config["notifiers"])
    for item in fired:
        print(f"[ci] ALERT {item['route']} {item['flight_date']} "
              f"{item['old_miles']}→{item['new_miles']} 渠道:{item['channels'] or '无'}")

    # 合并提醒历史
    alerts = fired + prev.get("alerts", [])
    new_state = {
        "updated_at": state.now_str(),
        "tracks": snapshot,
        "alerts": alerts[:100],
        "errors": errors,
        "login_alert_state": login_state,
    }
    state.save_state(new_state)
    print(f"[ci] 完成，静态数据已写入 {state.STATE_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
