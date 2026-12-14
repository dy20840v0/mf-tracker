"""Deterministic demo provider - produces realistic-looking award prices offline."""
from __future__ import annotations

import hashlib
import math
from datetime import date, datetime

from .base import BaseProvider, PriceRecord

# name, IATA, lat, lon
AIRPORTS: dict[str, tuple[str, float, float]] = {
    "XMN": ("厦门", 24.54, 118.13),
    "FOC": ("福州", 26.00, 119.33),
    "PEK": ("北京首都", 40.08, 116.58),
    "PKX": ("北京大兴", 39.51, 116.41),
    "SHA": ("上海虹桥", 31.20, 121.34),
    "PVG": ("上海浦东", 31.14, 121.81),
    "CAN": ("广州", 23.39, 113.30),
    "SZX": ("深圳", 22.64, 113.81),
    "CTU": ("成都双流", 30.57, 103.95),
    "TFU": ("成都天府", 30.31, 104.44),
    "CKG": ("重庆", 29.72, 106.64),
    "XIY": ("西安", 34.45, 108.75),
    "KMG": ("昆明", 25.10, 102.93),
    "HGH": ("杭州", 30.23, 120.43),
    "NKG": ("南京", 31.74, 118.86),
    "WUH": ("武汉", 30.78, 114.21),
    "CSX": ("长沙", 28.19, 113.22),
    "TAO": ("青岛", 36.27, 120.37),
    "TSN": ("天津", 39.12, 117.35),
    "SHE": ("沈阳", 41.64, 123.48),
    "HRB": ("哈尔滨", 45.62, 126.25),
    "DLC": ("大连", 38.97, 121.54),
    "SYX": ("三亚", 18.30, 109.41),
    "HAK": ("海口", 19.93, 110.46),
    "KUL": ("吉隆坡", 2.75, 101.71),
    "BKK": ("曼谷", 13.69, 100.75),
    "SIN": ("新加坡", 1.36, 103.99),
    "NRT": ("东京", 35.77, 140.39),
    "ICN": ("首尔", 37.46, 126.44),
    "HKG": ("中国香港", 22.31, 113.91),
    "MFM": ("中国澳门", 22.13, 113.59),
    "TPE": ("中国台北", 25.08, 121.23),
    "TSA": ("台北松山", 25.07, 121.55),
    "KHH": ("高雄", 22.58, 120.30),
    "TAJ": ("台东", 22.75, 121.15),
    "HUN": ("花莲", 24.03, 121.62),
    "JMG": ("澎湖马公", 23.57, 119.63),
    # 福建
    "JJN": ("泉州晋江", 24.78, 118.60),
    "XMS": ("武夷山", 27.72, 117.99),
    "LCX": ("龙岩", 25.10, 117.05),
    # 华东
    "NGB": ("宁波", 29.87, 121.50),
    "WUX": ("无锡", 31.49, 120.43),
    "SZV": ("苏州", 31.30, 120.62),
    "TNA": ("济南", 36.86, 116.85),
    # 华北
    "SJW": ("石家庄", 38.28, 114.70),
    "TYN": ("太原", 37.86, 112.55),
    "HET": ("呼和浩特", 40.85, 111.75),
    "HDG": ("邯郸", 36.63, 114.42),
    # 东北
    "CGQ": ("长春", 43.90, 125.68),
    "MDG": ("牡丹江", 44.57, 129.57),
    "JNZ": ("锦州", 41.10, 121.10),
    "YNT": ("烟台", 37.40, 121.33),
    "WEH": ("威海", 37.40, 122.10),
    # 华中
    "LYA": ("洛阳", 34.75, 112.39),
    "YCU": ("运城", 35.05, 111.02),
    "CGD": ("常德", 29.05, 111.75),
    "YIH": ("宜昌", 30.70, 111.46),
    # 华南
    "ZUH": ("珠海", 22.01, 113.38),
    "SWZ": ("惠州", 23.19, 114.59),
    "SWA": ("揭阳潮汕", 23.55, 116.50),
    "BAR": ("湛江", 21.22, 110.21),
    "KWL": ("桂林", 25.22, 110.04),
    "LZH": ("柳州", 24.39, 109.30),
    "NNG": ("南宁", 22.61, 108.17),
    "KWE": ("贵阳", 26.54, 106.80),
    # 西南 / 西北
    "DIG": ("迪庆香格里拉", 27.79, 99.68),
    "LXA": ("拉萨", 29.30, 91.14),
    "LHW": ("兰州", 36.52, 103.61),
    "INC": ("银川", 38.32, 106.23),
    "XNN": ("西宁", 36.64, 101.78),
    "URC": ("乌鲁木齐", 43.91, 87.47),
    # 国际
    "HND": ("东京羽田", 35.55, 139.78),
    "KIX": ("大阪关西", 34.43, 135.24),
    "GMP": ("首尔金浦", 37.56, 126.80),
}

CABIN_MULTIPLIER = {
    "ECONOMY": 1.0,
    "PREMIUM_ECONOMY": 1.25,
    "BUSINESS": 2.0,
    "FIRST": 2.8,
}

# Approximate high-season windows (month, day ranges)
PEAK_WINDOWS = {(1, 20, 2, 10), (4, 28, 5, 5), (7, 1, 8, 31), (9, 28, 10, 8), (12, 20, 12, 31)}


def _havelkm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _stable_noise(*parts: str) -> float:
    h = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


def _is_peak(d: date) -> bool:
    for sm, sd, em, ed in PEAK_WINDOWS:
        start = date(d.year, sm, sd)
        end = date(d.year, em, ed)
        if start <= d <= end:
            return True
    return False


class DemoProvider(BaseProvider):
    name = "demo"

    def fetch(self, origin: str, destination: str, flight_date: str,
              cabin: str = "ECONOMY") -> PriceRecord | None:
        try:
            d = date.fromisoformat(flight_date)
        except ValueError:
            return None

        o = AIRPORTS.get(origin.upper())
        dst = AIRPORTS.get(destination.upper())
        if not o or not dst:
            # Unknown airport - still produce a plausible number using a hash
            km = 800 + int(_stable_noise(origin, destination) * 1800)
        else:
            km = _havelkm(o[1], o[2], dst[1], dst[2])

        # Base award miles: domestic short ~6000, long ~25000
        base = 3500 + km * 6.2
        if km > 4000:
            base *= 0.85

        # Weekend premium
        if d.weekday() in (4, 5, 6):
            base *= 1.12
        # Peak season premium
        if _is_peak(d):
            base *= 1.28

        # Advance purchase: last-minute costs more
        days_out = (d - date.today()).days
        if days_out < 7:
            base *= 1.35
        elif days_out < 14:
            base *= 1.18
        elif days_out < 30:
            base *= 1.05

        # Deterministic per-date noise, including occasional low-fare "sweet spots"
        noise = _stable_noise(origin, destination, flight_date, cabin)
        if noise < 0.09:
            base *= 0.62
        elif noise < 0.24:
            base *= 0.80
        elif noise > 0.92:
            base *= 1.22
        else:
            base *= 0.92 + noise * 0.16

        base *= CABIN_MULTIPLIER.get(cabin.upper(), 1.0)
        miles = int(round(base / 500) * 500)
        # No award seat on ~4% of dates
        if _stable_noise("seat", origin, destination, flight_date, cabin) < 0.04:
            return None

        taxes = round(50 + km * 0.045 + (200 if km > 3000 else 0), 2)
        return PriceRecord(
            origin=origin.upper(),
            destination=destination.upper(),
            flight_date=flight_date,
            miles=miles,
            cabin=cabin.upper(),
            taxes=taxes,
            source="demo",
            flight_no=f"MF{1000 + int(_stable_noise('flt', origin, destination, flight_date) * 8000)}",
            dep_time=f"{7 + int(_stable_noise('time', origin, destination, flight_date) * 13):02d}:{0 if noise < .5 else 30:02d}",
            fetched_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
