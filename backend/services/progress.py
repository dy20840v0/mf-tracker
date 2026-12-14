"""Thread-safe in-memory job progress registry for background refreshes."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Any, Callable

_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_MAX_JOBS = 30  # keep only the most recent jobs


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def create_job(total: int, meta: dict[str, Any] | None = None) -> str:
    """Create a new job and return its id."""
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "status": "running",
        "done": 0,
        "total": total,
        "found": 0,
        "current_date": "",
        "message": "正在连接厦航官网，查询首个日期（约需 5 秒）…",
        "error": None,
        "result": None,
        "started_at": _now(),
        "finished_at": None,
    }
    if meta:
        job.update(meta)
    with _lock:
        _jobs[job_id] = job
        # prune oldest finished jobs
        if len(_jobs) > _MAX_JOBS:
            oldest = [k for k, v in _jobs.items() if v.get("status") != "running"]
            for k in oldest[: len(_jobs) - _MAX_JOBS]:
                _jobs.pop(k, None)
    return job_id


def update(job_id: str, **fields: Any) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(fields)


def progress_callback(job_id: str) -> Callable[[int, int, str, int], None]:
    """Return a callback(done, total, date, found) bound to a job."""

    def cb(done: int, total: int, date: str, found: int) -> None:
        update(job_id, done=done, total=total, current_date=date, found=found,
               message=f"正在查询 {date} …（{done}/{total}）")

    return cb


def finish(job_id: str, result: Any = None, error: str | None = None) -> None:
    status = "error" if error else "done"
    update(job_id, status=status, result=result, error=error,
           finished_at=_now(),
           message=("刷新失败" if error else f"完成，获取 {len(result.get('prices', [])) if isinstance(result, dict) else 0} 个价格"))


def get(job_id: str) -> dict[str, Any] | None:
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None
