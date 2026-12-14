"""Background scheduler for periodic price refresh and drop checks."""
from __future__ import annotations

from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from . import db
from .services import prices

_scheduler: BackgroundScheduler | None = None


def refresh_job() -> None:
    if not db.list_tracks(enabled_only=True):
        return
    try:
        prices.refresh_tracked()
        prices.check_drops()
    except Exception as exc:  # noqa: BLE001
        db.log_fetch("scheduler", "error", f"刷新任务异常: {exc}")


def start() -> BackgroundScheduler:
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler
    _scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
    interval = int(db.get_setting("refresh_interval_minutes") or 30)
    # NOTE: do NOT pass next_run_time=None — APScheduler treats that as a
    # paused job that never fires. Omit it so the trigger computes the next run.
    _scheduler.add_job(refresh_job, IntervalTrigger(minutes=max(5, interval)),
                       id="refresh", replace_existing=True)
    _scheduler.start()
    return _scheduler


def restart() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
    _scheduler = None
    start()


def status() -> dict:
    interval = int(db.get_setting("refresh_interval_minutes") or 30)
    job = _scheduler.get_job("refresh") if _scheduler else None
    return {
        "running": bool(_scheduler and _scheduler.running),
        "interval_minutes": interval,
        "next_run": str(job.next_run_time) if job and job.next_run_time else None,
        "now": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
