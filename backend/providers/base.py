"""Base interface for price data providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from typing import Any


@dataclass
class PriceRecord:
    origin: str
    destination: str
    flight_date: str          # YYYY-MM-DD
    miles: int                # award miles required
    cabin: str = "ECONOMY"
    taxes: float = 0.0
    currency: str = "CNY"
    source: str = "demo"
    flight_no: str | None = None
    dep_time: str | None = None
    fetched_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BaseProvider(ABC):
    name = "base"

    @abstractmethod
    def fetch(self, origin: str, destination: str, flight_date: str,
              cabin: str = "ECONOMY") -> PriceRecord | None:
        """Fetch one price. Return None when no award seat / no data."""
        raise NotImplementedError

    def fetch_range(self, origin: str, destination: str, dates: list[str],
                    cabin: str = "ECONOMY", on_progress=None) -> list[PriceRecord]:
        results = []
        total = len(dates)
        for i, d in enumerate(dates, 1):
            try:
                rec = self.fetch(origin, destination, d, cabin)
                if rec:
                    results.append(rec)
            except Exception as exc:  # noqa: BLE001 - keep the batch alive
                print(f"[{self.name}] {origin}-{destination} {d} failed: {exc}")
            if on_progress:
                on_progress(i, total, d, len(results))
        return results
