"""Manual provider - reads prices the user entered through the web UI."""
from __future__ import annotations

from datetime import datetime

from .. import db
from .base import BaseProvider, PriceRecord


class ManualProvider(BaseProvider):
    name = "manual"

    def fetch(self, origin: str, destination: str, flight_date: str,
              cabin: str = "ECONOMY") -> PriceRecord | None:
        row = db.get_price(origin, destination, flight_date, cabin)
        if not row or row.get("source") != "manual":
            return None
        return PriceRecord(
            origin=row["origin"],
            destination=row["destination"],
            flight_date=row["flight_date"],
            miles=int(row["miles"]),
            cabin=row["cabin"],
            taxes=float(row.get("taxes") or 0),
            source="manual",
            fetched_at=row.get("fetched_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
