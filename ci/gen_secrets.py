"""从本地 data/tracker.db 生成 GitHub Secrets 配置文本。

本地运行：
    python -m ci.gen_secrets

会打印四个 Secret 的值（XIAMEN_SEARCH_URL / XIAMEN_TRACKS /
XIAMEN_NOTIFIERS / XIAMEN_STORAGE_STATE 说明），复制到仓库
Settings → Secrets and variables → Actions 中即可。
登录态 XIAMEN_STORAGE_STATE 需另外用 ci.export_cookies 生成。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import db  # noqa: E402


def main() -> int:
    scraper = db.get_setting("scraper") or {}
    notifiers = db.get_setting("notifiers") or {}

    tracks = []
    for t in db.list_tracks(enabled_only=True):
        tracks.append({
            "origin": t["origin"],
            "destination": t["destination"],
            "flight_date": t["flight_date"],
            "cabin": t["cabin"],
            "target_miles": t.get("target_miles"),
            "alert_on_drop": bool(t.get("alert_on_drop")),
        })

    print("=" * 60)
    print("Secret: XIAMEN_SEARCH_URL")
    print("=" * 60)
    print(scraper.get("search_url_template") or "(空，请填写)")

    print("\n" + "=" * 60)
    print("Secret: XIAMEN_TRACKS")
    print("=" * 60)
    print(json.dumps(tracks, ensure_ascii=False))

    print("\n" + "=" * 60)
    print("Secret: XIAMEN_NOTIFIERS（只推送启用的渠道）")
    print("=" * 60)
    enabled = {k: v for k, v in notifiers.items()
               if isinstance(v, dict) and v.get("enabled")}
    print(json.dumps(enabled, ensure_ascii=False))

    print("\n" + "=" * 60)
    print("Secret: XIAMEN_STORAGE_STATE")
    print("=" * 60)
    print("用 `python -m ci.export_cookies` 导出，把 storage_state_b64.txt 的内容填入。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
