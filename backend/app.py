"""Flask application and REST API."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import db, scheduler  # noqa: E402
from backend.providers import available_providers  # noqa: E402
from backend.providers.demo import AIRPORTS  # noqa: E402
from backend.services import notifier, prices, progress  # noqa: E402

app = Flask(__name__, static_folder=str(ROOT / "static"),
            template_folder=str(ROOT / "templates"), static_url_path="/static")
app.json.ensure_ascii = False


@app.route("/")
def index():
    return send_from_directory(ROOT / "templates", "index.html")


def ok(data=None, **extra):
    payload = {"ok": True}
    if data is not None:
        payload["data"] = data
    payload.update(extra)
    return jsonify(payload)


def fail(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


# ---------- meta ----------

@app.get("/api/meta")
def api_meta():
    return ok({
        "airports": [
            {"code": code, "name": name, "lat": lat, "lon": lon}
            for code, (name, lat, lon) in AIRPORTS.items()
        ],
        "providers": available_providers(),
        "scheduler": scheduler.status(),
        "provider": db.get_setting("provider"),
    })


# ---------- prices ----------

@app.get("/api/prices")
def api_prices():
    origin = request.args.get("origin", "XMN").upper()
    destination = request.args.get("destination", "PEK").upper()
    month = request.args.get("month") or None
    cabin = request.args.get("cabin") or None
    return ok(db.get_prices(origin, destination, month, cabin))


def _run_refresh(job_id: str, origin: str, destination: str, dates: list[str],
                 cabin: str, provider_name: str | None) -> None:
    """Execute a refresh in the background, reporting progress to the job."""
    try:
        result = prices.refresh_dates(
            origin, destination, dates, cabin, provider_name,
            on_progress=progress.progress_callback(job_id),
        )
        progress.finish(job_id, result=result)
    except Exception as exc:  # noqa: BLE001
        db.log_fetch(provider_name or "auto", "error", str(exc))
        progress.finish(job_id, error=str(exc))


@app.post("/api/prices/refresh")
def api_refresh():
    body = request.get_json(silent=True) or {}
    origin = str(body.get("origin") or "XMN").upper()
    destination = str(body.get("destination") or "PEK").upper()
    cabin = str(body.get("cabin") or "ECONOMY").upper()
    month = body.get("month")
    provider_name = body.get("provider") or None

    if month:
        try:
            year, mon = int(month[:4]), int(month[5:7])
        except (ValueError, TypeError):
            return fail("月份格式错误")
        dates = prices.month_dates(year, mon)
    else:
        dates = body.get("dates") or []
    if not dates:
        return fail("请提供 month 或 dates")

    # Backward-compatible synchronous mode (used by internal callers/tests).
    if body.get("sync") is True:
        try:
            result = prices.refresh_dates(origin, destination, dates, cabin, provider_name)
            return ok(result)
        except Exception as exc:  # noqa: BLE001
            db.log_fetch(provider_name or "auto", "error", str(exc))
            return fail(str(exc), 500)

    job_id = progress.create_job(len(dates), {
        "origin": origin, "destination": destination,
        "cabin": cabin, "month": month,
    })
    threading.Thread(
        target=_run_refresh,
        args=(job_id, origin, destination, dates, cabin, provider_name),
        daemon=True,
    ).start()
    return ok({"job_id": job_id, "total": len(dates)})


@app.get("/api/refresh-status/<job_id>")
def api_refresh_status(job_id: str):
    job = progress.get(job_id)
    if not job:
        return fail("任务不存在或已过期", 404)
    return ok(job)


@app.post("/api/prices/manual")
def api_manual_price():
    body = request.get_json(silent=True) or {}
    try:
        rec = {
            "origin": str(body["origin"]).upper(),
            "destination": str(body["destination"]).upper(),
            "flight_date": str(body["flight_date"]),
            "cabin": str(body.get("cabin") or "ECONOMY").upper(),
            "miles": int(body["miles"]),
            "taxes": float(body.get("taxes") or 0),
            "currency": "CNY",
            "source": "manual",
            "flight_no": body.get("flight_no"),
            "dep_time": body.get("dep_time"),
            "fetched_at": db.now(),
        }
    except (KeyError, ValueError, TypeError) as exc:
        return fail(f"参数错误: {exc}")
    db.upsert_price(rec)
    return ok(rec)


@app.get("/api/history")
def api_history():
    return ok(db.get_history(
        request.args.get("origin", "XMN").upper(),
        request.args.get("destination", "PEK").upper(),
        request.args.get("date", ""),
        request.args.get("cabin", "ECONOMY").upper(),
        int(request.args.get("limit", 200)),
    ))


# ---------- tracks ----------

@app.get("/api/tracks")
def api_tracks():
    return ok(db.list_tracks())


@app.post("/api/tracks")
def api_add_track():
    body = request.get_json(silent=True) or {}
    try:
        data = {
            "origin": str(body["origin"]).upper(),
            "destination": str(body["destination"]).upper(),
            "flight_date": str(body["flight_date"]),
            "cabin": str(body.get("cabin") or "ECONOMY").upper(),
            "target_miles": int(body["target_miles"]) if body.get("target_miles") else None,
        }
    except (KeyError, ValueError, TypeError) as exc:
        return fail(f"参数错误: {exc}")
    price = db.get_price(data["origin"], data["destination"], data["flight_date"], data["cabin"])
    if price:
        data["baseline_miles"] = int(price["miles"])
        data["lowest_miles"] = int(price["miles"])
        data["last_miles"] = int(price["miles"])
    track = db.add_track(data)
    return ok(track)


@app.put("/api/tracks/<int:track_id>")
def api_update_track(track_id: int):
    body = request.get_json(silent=True) or {}
    if "target_miles" in body and body["target_miles"] not in (None, ""):
        body["target_miles"] = int(body["target_miles"])
    elif "target_miles" in body:
        body["target_miles"] = None
    return ok(db.update_track(track_id, body))


@app.delete("/api/tracks/<int:track_id>")
def api_delete_track(track_id: int):
    db.delete_track(track_id)
    return ok({"deleted": track_id})


@app.post("/api/check-now")
def api_check_now():
    try:
        fired = prices.check_drops(cooldown_hours=0)
        return ok({"fired": fired})
    except Exception as exc:  # noqa: BLE001
        return fail(str(exc), 500)


@app.get("/api/alerts")
def api_alerts():
    return ok(db.list_alerts(int(request.args.get("limit", 100))))


# ---------- settings ----------

@app.get("/api/settings")
def api_settings():
    return ok(db.get_all_settings())


@app.post("/api/settings")
def api_save_settings():
    body = request.get_json(silent=True) or {}
    for key, value in body.items():
        if key in db.DEFAULT_SETTINGS:
            db.set_setting(key, value)
    interval = int(db.get_all_settings().get("refresh_interval_minutes") or 30)
    scheduler.restart()
    return ok(db.get_all_settings())


@app.post("/api/settings/test-notification")
def api_test_notification():
    body = request.get_json(silent=True) or {}
    channels = body.get("channels") or None
    results = notifier.notify(
        "厦航积分票跟踪器 · 测试消息",
        ["这是一条测试消息", "如果您看到它，说明提醒渠道配置正确。"],
        channels,
    )
    return ok(results)


@app.post("/api/provider/open-login")
def api_open_login():
    body = request.get_json(silent=True) or {}
    if body.get("provider") != "playwright":
        return fail("仅网页采集数据源需要登录")
    from backend.providers.playwright_scraper import PlaywrightScraper
    scraper = PlaywrightScraper()
    scraper.cfg.update(body.get("scraper") or {})
    try:
        message = scraper.open_login()
        return ok({"message": message})
    except Exception as exc:  # noqa: BLE001
        return fail(str(exc), 500)


@app.get("/api/logs")
def api_logs():
    return ok(db.list_fetch_logs(int(request.args.get("limit", 50))))


@app.get("/api/health")
def api_health():
    return ok({"status": "healthy", "scheduler": scheduler.status()})


def main() -> None:
    scheduler.start()
    port = int(__import__("os").environ.get("PORT", 8765))
    print(f"\n  厦航积分票跟踪器已启动: http://127.0.0.1:{port}\n")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
