from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


def create_job(job_type: str) -> str:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def update_progress(job_id: str, percent: int, message: str | None = None) -> None:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def mark_completed(job_id: str, result: dict[str, Any]) -> None:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def mark_failed(job_id: str, error: dict[str, Any]) -> None:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def mark_cancelled(job_id: str) -> None:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def get_job(job_id: str) -> dict[str, Any]:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def request_cancel(job_id: str) -> None:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def is_cancel_requested(job_id: str) -> bool:
    raise NotImplementedError("TODO (PDC9-07): integrasi PDC-7 / fallback in-memory")


def copy_job_row(job_id: str, staging_db_path: str) -> None:
    raise NotImplementedError("TODO (PDC9-07): salin baris job ke library.db staging")


@contextmanager
def swap_guard(job_id: str) -> Iterator[None]:
    raise NotImplementedError("TODO (PDC9-07): threading.Lock saat swap")
    yield
