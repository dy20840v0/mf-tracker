"""Provider factory."""
from __future__ import annotations

from .. import db
from .base import BaseProvider, PriceRecord
from .demo import DemoProvider
from .http_api import HttpApiProvider
from .manual import ManualProvider
from .playwright_scraper import PlaywrightScraper

_REGISTRY: dict[str, type[BaseProvider]] = {
    "demo": DemoProvider,
    "manual": ManualProvider,
    "custom_api": HttpApiProvider,
    "playwright": PlaywrightScraper,
}


def get_provider(name: str | None = None) -> BaseProvider:
    name = name or db.get_setting("provider") or "demo"
    cls = _REGISTRY.get(name, DemoProvider)
    return cls()


def available_providers() -> list[dict[str, str]]:
    return [
        {"value": "demo", "label": "演示数据（离线可用）"},
        {"value": "playwright", "label": "厦航网页采集（需登录）"},
        {"value": "custom_api", "label": "自定义 API"},
        {"value": "manual", "label": "仅手动录入"},
    ]


__all__ = ["BaseProvider", "PriceRecord", "get_provider", "available_providers"]
