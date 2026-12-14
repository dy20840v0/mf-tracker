"""SQLite data access layer for the award-ticket tracker."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "tracker.db"

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    origin        TEXT NOT NULL,
    destination   TEXT NOT NULL,
    flight_date   TEXT NOT NULL,
    cabin         TEXT NOT NULL DEFAULT 'ECONOMY',
    miles         INTEGER NOT NULL,
    taxes         REAL NOT NULL DEFAULT 0,
    currency      TEXT NOT NULL DEFAULT 'CNY',
    source        TEXT NOT NULL DEFAULT 'demo',
    flight_no     TEXT,
    dep_time      TEXT,
    fetched_at    TEXT NOT NULL,
    UNIQUE(origin, destination, flight_date, cabin)
);

CREATE TABLE IF NOT EXISTS price_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    origin        TEXT NOT NULL,
    destination   TEXT NOT NULL,
    flight_date   TEXT NOT NULL,
    cabin         TEXT NOT NULL DEFAULT 'ECONOMY',
    miles         INTEGER NOT NULL,
    taxes         REAL NOT NULL DEFAULT 0,
    source        TEXT NOT NULL DEFAULT 'demo',
    recorded_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_lookup
    ON price_history(origin, destination, flight_date, cabin, recorded_at);

CREATE TABLE IF NOT EXISTS tracks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    origin         TEXT NOT NULL,
    destination    TEXT NOT NULL,
    flight_date    TEXT NOT NULL,
    cabin          TEXT NOT NULL DEFAULT 'ECONOMY',
    target_miles   INTEGER,
    baseline_miles INTEGER,
    lowest_miles   INTEGER,
    last_miles     INTEGER,
    enabled        INTEGER NOT NULL DEFAULT 1,
    alert_on_drop  INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    last_alert_at  TEXT,
    UNIQUE(origin, destination, flight_date, cabin)
);

CREATE TABLE IF NOT EXISTS alerts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id     INTEGER,
    origin       TEXT NOT NULL,
    destination  TEXT NOT NULL,
    flight_date  TEXT NOT NULL,
    cabin        TEXT NOT NULL,
    old_miles    INTEGER,
    new_miles    INTEGER,
    drop_miles   INTEGER,
    channels     TEXT,
    message      TEXT,
    status       TEXT DEFAULT 'sent',
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fetch_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    provider    TEXT NOT NULL,
    status      TEXT NOT NULL,
    detail      TEXT,
    created_at  TEXT NOT NULL
);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "provider": "demo",
    "refresh_interval_minutes": 30,
    "lookahead_days": 120,
    "login_alert_cooldown_hours": 24,
    "notifiers": {
        "wecom": {"enabled": False, "webhook": ""},
        "dingtalk": {"enabled": False, "webhook": "", "secret": ""},
        "serverchan": {"enabled": False, "sendkey": ""},
        "email": {
            "enabled": False,
            "smtp_host": "",
            "smtp_port": 465,
            "smtp_user": "",
            "smtp_password": "",
            "sender": "",
            "recipients": "",
            "use_ssl": True,
        },
        "webhook": {"enabled": False, "url": "", "method": "POST"},
    },
    "scraper": {
        "headless": True,
        "login_url": "https://www.xiamenair.com/zh-cn/",
        "search_url_template": "",
        "price_selector": "",
        "user_data_dir": "browser_profile",
    },
    "custom_api": {"url_template": "", "headers": {}, "price_json_path": ""},
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = _connect()
        _local.conn = conn
    return conn


@contextmanager
def transaction():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db() -> None:
    conn = _connect()
    try:
        conn.executescript(SCHEMA)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES(?,?,?)",
                (key, json.dumps(value, ensure_ascii=False), now()),
            )
        conn.commit()
    finally:
        conn.close()


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


# ---------- settings ----------

def get_setting(key: str) -> Any:
    row = get_conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["value"])
    except (ValueError, TypeError):
        return row["value"]


def get_all_settings() -> dict[str, Any]:
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    for row in get_conn().execute("SELECT key, value FROM settings"):
        try:
            out[row["key"]] = json.loads(row["value"])
        except (ValueError, TypeError):
            out[row["key"]] = row["value"]
    return out


def set_setting(key: str, value: Any) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), now()),
        )


# ---------- prices ----------

def upsert_price(price: dict[str, Any]) -> None:
    with transaction() as conn:
        conn.execute(
            """INSERT INTO prices(origin, destination, flight_date, cabin, miles, taxes,
                                  currency, source, flight_no, dep_time, fetched_at)
               VALUES(:origin,:destination,:flight_date,:cabin,:miles,:taxes,
                      :currency,:source,:flight_no,:dep_time,:fetched_at)
               ON CONFLICT(origin, destination, flight_date, cabin) DO UPDATE SET
                   miles=excluded.miles, taxes=excluded.taxes, source=excluded.source,
                   flight_no=excluded.flight_no, dep_time=excluded.dep_time,
                   fetched_at=excluded.fetched_at""",
            price,
        )
        conn.execute(
            """INSERT INTO price_history(origin, destination, flight_date, cabin,
                                          miles, taxes, source, recorded_at)
               VALUES(:origin,:destination,:flight_date,:cabin,:miles,:taxes,:source,:recorded_at)""",
            {**price, "recorded_at": price.get("fetched_at") or now()},
        )


def get_prices(origin: str, destination: str, month: str | None = None,
               cabin: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM prices WHERE origin=? AND destination=?"
    params: list[Any] = [origin, destination]
    if month:
        sql += " AND substr(flight_date,1,7)=?"
        params.append(month)
    if cabin:
        sql += " AND cabin=?"
        params.append(cabin)
    sql += " ORDER BY flight_date, cabin"
    return rows_to_dicts(get_conn().execute(sql, params).fetchall())


def get_price(origin: str, destination: str, flight_date: str,
              cabin: str = "ECONOMY") -> dict[str, Any] | None:
    row = get_conn().execute(
        "SELECT * FROM prices WHERE origin=? AND destination=? AND flight_date=? AND cabin=?",
        (origin, destination, flight_date, cabin),
    ).fetchone()
    return dict(row) if row else None


def get_history(origin: str, destination: str, flight_date: str,
                cabin: str = "ECONOMY", limit: int = 200) -> list[dict[str, Any]]:
    rows = get_conn().execute(
        """SELECT * FROM price_history
           WHERE origin=? AND destination=? AND flight_date=? AND cabin=?
           ORDER BY recorded_at DESC LIMIT ?""",
        (origin, destination, flight_date, cabin, limit),
    ).fetchall()
    return rows_to_dicts(rows)


# ---------- tracks ----------

def list_tracks(enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM tracks"
    if enabled_only:
        sql += " WHERE enabled=1"
    sql += " ORDER BY flight_date, origin, destination"
    return rows_to_dicts(get_conn().execute(sql).fetchall())


def get_track(track_id: int) -> dict[str, Any] | None:
    row = get_conn().execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
    return dict(row) if row else None


def add_track(data: dict[str, Any]) -> dict[str, Any]:
    ts = now()
    with transaction() as conn:
        cur = conn.execute(
            """INSERT INTO tracks(origin, destination, flight_date, cabin, target_miles,
                                  baseline_miles, lowest_miles, last_miles, enabled,
                                  alert_on_drop, created_at, updated_at)
               VALUES(:origin,:destination,:flight_date,:cabin,:target_miles,
                      :baseline_miles,:lowest_miles,:last_miles,:enabled,
                      :alert_on_drop,:created_at,:updated_at)
               ON CONFLICT(origin, destination, flight_date, cabin) DO UPDATE SET
                   target_miles=excluded.target_miles, enabled=excluded.enabled,
                   alert_on_drop=excluded.alert_on_drop, updated_at=excluded.updated_at""",
            {
                **data,
                "baseline_miles": data.get("baseline_miles"),
                "lowest_miles": data.get("lowest_miles"),
                "last_miles": data.get("last_miles"),
                "enabled": int(data.get("enabled", 1)),
                "alert_on_drop": int(data.get("alert_on_drop", 1)),
                "created_at": ts,
                "updated_at": ts,
            },
        )
        track_id = cur.lastrowid
    return get_track(track_id) or {}


def update_track(track_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {"target_miles", "enabled", "alert_on_drop", "baseline_miles",
               "lowest_miles", "last_miles", "last_alert_at"}
    fields = [k for k in data if k in allowed]
    if not fields:
        return get_track(track_id)
    sets = ", ".join(f"{k}=?" for k in fields)
    values = []
    for k in fields:
        v = data[k]
        if k in ("enabled", "alert_on_drop"):
            v = int(bool(v))
        values.append(v)
    with transaction() as conn:
        conn.execute(f"UPDATE tracks SET {sets}, updated_at=? WHERE id=?",
                     (*values, now(), track_id))
    return get_track(track_id)


def delete_track(track_id: int) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM tracks WHERE id=?", (track_id,))


# ---------- alerts ----------

def add_alert(data: dict[str, Any]) -> None:
    with transaction() as conn:
        conn.execute(
            """INSERT INTO alerts(track_id, origin, destination, flight_date, cabin,
                                  old_miles, new_miles, drop_miles, channels, message,
                                  status, created_at)
               VALUES(:track_id,:origin,:destination,:flight_date,:cabin,
                      :old_miles,:new_miles,:drop_miles,:channels,:message,
                      :status,:created_at)""",
            {**data, "created_at": data.get("created_at") or now()},
        )


def list_alerts(limit: int = 100) -> list[dict[str, Any]]:
    return rows_to_dicts(get_conn().execute(
        "SELECT * FROM alerts ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall())


# ---------- logs ----------

def log_fetch(provider: str, status: str, detail: str = "") -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO fetch_log(provider, status, detail, created_at) VALUES(?,?,?,?)",
            (provider, status, detail[:2000], now()),
        )


def list_fetch_logs(limit: int = 50) -> list[dict[str, Any]]:
    return rows_to_dicts(get_conn().execute(
        "SELECT * FROM fetch_log ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall())


init_db()
