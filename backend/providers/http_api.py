"""Custom HTTP API provider - user supplies URL template and a JSON path to the price."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

import requests

from .. import db
from .base import BaseProvider, PriceRecord


def _dig(obj: Any, path: str) -> Any:
    if not path:
        return obj
    cur = obj
    for part in path.split("."):
        m = re.fullmatch(r"(\w+)(?:\[(\d+)\])?", part)
        if not m:
            return None
        key, idx = m.group(1), m.group(2)
        if isinstance(cur, dict):
            cur = cur.get(key)
        else:
            return None
        if cur is None:
            return None
        if idx is not None:
            if isinstance(cur, list) and int(idx) < len(cur):
                cur = cur[int(idx)]
            else:
                return None
    return cur


class HttpApiProvider(BaseProvider):
    name = "custom_api"

    def __init__(self) -> None:
        cfg = db.get_setting("custom_api") or {}
        self.cfg = cfg
        self.session = requests.Session()
        self.session.headers.update(cfg.get("headers") or {})

    def fetch(self, origin: str, destination: str, flight_date: str,
              cabin: str = "ECONOMY") -> PriceRecord | None:
        template = (self.cfg.get("url_template") or "").strip()
        if not template:
            raise RuntimeError("未配置自定义 API 的 URL 模板")
        url = template.format(
            origin=origin, destination=destination, date=flight_date,
            flight_date=flight_date, cabin=cabin,
        )
        resp = self.session.get(url, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        path = self.cfg.get("price_json_path") or ""
        value = _dig(data, path)
        if value is None:
            return None
        if isinstance(value, dict):
            miles = int(value.get("miles") or value.get("points") or value.get("price") or 0)
            taxes = float(value.get("taxes") or 0)
        else:
            miles = int(str(value).replace(",", "").strip())
            taxes = 0.0
        if miles <= 0:
            return None
        return PriceRecord(
            origin=origin, destination=destination, flight_date=flight_date,
            miles=miles, cabin=cabin.upper(), taxes=taxes, source="custom_api",
            fetched_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
