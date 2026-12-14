"""CI 配置与状态持久化。

GitHub Actions 每次运行都是全新容器，本地的 data/tracker.db 不会保留。
这里用两个 GitHub Secrets 提供输入，用站点目录下的 data.json 保存状态：

  XIAMEN_TRACKS   JSON 数组，要跟踪的航线/日期，例如：
                  [{"origin":"FOC","destination":"CAN","flight_date":"2027-01-09",
                    "cabin":"ECONOMY","target_miles":7000,"alert_on_drop":true}]
  XIAMEN_NOTIFIERS JSON 对象，通知渠道配置（与本地 settings.notifiers 同结构）

状态文件 site/data.json 同时作为静态网页的数据源，实现「一次采集，两处使用」。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"
STATE_FILE = SITE_DIR / "data.json"


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_json_env(name: str, default: Any) -> Any:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"环境变量 {name} 不是合法 JSON：{exc}") from exc


def load_config() -> dict[str, Any]:
    """读取跟踪项与通知配置。"""
    tracks_raw = _read_json_env("XIAMEN_TRACKS", [])
    notifiers_raw = _read_json_env("XIAMEN_NOTIFIERS", {})

    tracks = []
    for t in tracks_raw if isinstance(tracks_raw, list) else []:
        rec = {
            "origin": str(t.get("origin", "")).upper().strip(),
            "destination": str(t.get("destination", "")).upper().strip(),
            "flight_date": str(t.get("flight_date", "")).strip(),
            "cabin": str(t.get("cabin") or "ECONOMY").upper().strip(),
            "target_miles": t.get("target_miles"),
            "alert_on_drop": t.get("alert_on_drop", True),
        }
        if rec["origin"] and rec["destination"] and len(rec["flight_date"]) == 10:
            tracks.append(rec)

    if not tracks:
        raise RuntimeError(
            "未配置任何跟踪项：请设置 GitHub Secret XIAMEN_TRACKS（JSON 数组）。"
        )
    return {"tracks": tracks, "notifiers": notifiers_raw or {}}


def track_key(t: dict[str, Any]) -> str:
    return f"{t['origin']}-{t['destination']}-{t['flight_date']}-{t['cabin']}"


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "tracks" in data:
                return data
        except (json.JSONDecodeError, OSError):
            pass
    return {"updated_at": "", "tracks": {}, "alerts": []}


def save_state(state: dict[str, Any]) -> None:
    state["updated_at"] = now_str()
    SITE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
