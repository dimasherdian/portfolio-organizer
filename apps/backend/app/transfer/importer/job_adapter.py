from collections.abc import Iterator
from contextlib import contextmanager
import copy
import json
import threading
import time
from typing import Any
import uuid

try:
    from app.jobs import manager as _real_manager
except ImportError:
    _real_manager = None

_TERMINAL_STATUSES = ("completed", "failed", "cancelled")
_job_lock = threading.RLock()
_fallback_jobs: dict[str, dict[str, Any]] = {}
_fallback_active = False


def _use_real_manager() -> bool:
    return (
        _real_manager is not None
        and not _fallback_active
        and hasattr(_real_manager, "export_job")
        and hasattr(_real_manager, "restore_job")
    )


def _activate_fallback() -> None:
    global _fallback_active
    _fallback_active = True


def reset_fallback_state() -> None:
    """Bersihkan state fallback in-memory (dipakai test agar terisolasi)."""
    global _fallback_active
    with _job_lock:
        _fallback_jobs.clear()
        _fallback_active = False


def create_job(job_type: str) -> str:
    if _use_real_manager():
        try:
            return _real_manager.create_job(job_type)
        except NotImplementedError:
            _activate_fallback()

    job_id = str(uuid.uuid4())
    with _job_lock:
        _fallback_jobs[job_id] = {
            "id": job_id,
            "type": job_type,
            "status": "queued",
            "progress": 0,
            "result": None,
            "error": None,
            "cancel_requested": 0,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    return job_id


def update_progress(job_id: str, percent: int, message: str | None = None) -> None:
    del message  # kontrak PDC-7: parameter diterima tetapi diabaikan (D-004)
    if _use_real_manager():
        _real_manager.update_progress(job_id, percent)
        return

    with _job_lock:
        job = _fallback_jobs.get(job_id)
        if job is not None:
            job["status"] = "running"
            job["progress"] = percent


def mark_completed(job_id: str, result: dict[str, Any]) -> None:
    if _use_real_manager():
        _real_manager.mark_completed(job_id, result)
        return

    with _job_lock:
        job = _fallback_jobs.get(job_id)
        if job is not None:
            job["status"] = "completed"
            job["progress"] = 100
            job["result"] = json.dumps(result)


def mark_failed(job_id: str, error: dict[str, Any]) -> None:
    if _use_real_manager():
        _real_manager.mark_failed(job_id, error)
        return

    with _job_lock:
        job = _fallback_jobs.get(job_id)
        if job is not None:
            job["status"] = "failed"
            job["error"] = json.dumps(error)


def mark_cancelled(job_id: str) -> None:
    if _use_real_manager():
        _real_manager.mark_cancelled(job_id)
        return

    with _job_lock:
        job = _fallback_jobs.get(job_id)
        if job is not None:
            job["status"] = "cancelled"


def get_job(job_id: str) -> dict[str, Any]:
    if _use_real_manager():
        return _real_manager.get_job(job_id)

    with _job_lock:
        row = _fallback_jobs.get(job_id)
        if row is None:
            raise KeyError(job_id)
        data = copy.deepcopy(row)

    if data["result"]:
        data["result"] = json.loads(data["result"])
    if data["error"]:
        data["error"] = json.loads(data["error"])
    data["cancel_requested"] = bool(data["cancel_requested"])
    return data


def request_cancel(job_id: str) -> None:
    if _use_real_manager():
        _real_manager.request_cancel(job_id)
        return

    with _job_lock:
        row = _fallback_jobs.get(job_id)
        if row is None:
            raise KeyError(job_id)
        if row["status"] in _TERMINAL_STATUSES:
            return
        row["cancel_requested"] = 1


def is_cancel_requested(job_id: str) -> bool:
    if _use_real_manager():
        return _real_manager.is_cancel_requested(job_id)

    with _job_lock:
        row = _fallback_jobs.get(job_id)
        return bool(row and row["cancel_requested"])


def export_job(job_id: str) -> dict[str, Any]:
    """D-014: snapshot row job mentah sebelum library.db di-swap."""
    if _use_real_manager():
        if not hasattr(_real_manager, "export_job"):
            raise RuntimeError(
                "app.jobs.manager belum menyediakan export_job() sesuai D-014."
            )
        return _real_manager.export_job(job_id)

    with _job_lock:
        row = _fallback_jobs.get(job_id)
        if row is None:
            raise KeyError(job_id)
        return copy.deepcopy(row)


def restore_job(snapshot: dict[str, Any]) -> None:
    """D-014: pulihkan snapshot export_job() ke library.db baru setelah swap."""
    if _use_real_manager():
        if not hasattr(_real_manager, "restore_job"):
            raise RuntimeError(
                "app.jobs.manager belum menyediakan restore_job() sesuai D-014."
            )
        _real_manager.restore_job(snapshot)
        return

    with _job_lock:
        _fallback_jobs[snapshot["id"]] = copy.deepcopy(snapshot)


@contextmanager
def swap_guard(job_id: str) -> Iterator[None]:
    """Jaga critical section saat swap agar akses in-memory tetap ter-serialize."""
    del job_id
    with _job_lock:
        yield
