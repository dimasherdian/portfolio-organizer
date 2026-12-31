import asyncio
import shutil
import sqlite3
import uuid
from pathlib import Path

from app import db

from .backup_adapter import backup_before_swap, check_staging_schema
from .domain import PackageCorruptError, to_error_payload
from .job_adapter import (
    export_job,
    is_cancel_requested,
    mark_cancelled,
    mark_completed,
    mark_failed,
    restore_job,
    swap_guard,
    update_progress,
)
from .stage_fs import stage_package
from .swap_fs import swap_in
from .verify_fs import verify_package

JOB_TYPE = "package_import"


def _checkpoint_wal_before_backup(db_path: Path) -> None:
    if not db_path.exists():
        return
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()


async def run_import(job_id: str, package_path: str) -> None:
    data_dir = Path(db.DATA_DIR)
    staging = data_dir.parent / f".staging-{uuid.uuid4().hex}"

    try:
        await asyncio.to_thread(
            stage_package,
            package_path,
            str(staging),
            on_progress=lambda p: update_progress(job_id, int(p * 0.4)),
            is_cancelled=lambda: is_cancel_requested(job_id),
        )
        if is_cancel_requested(job_id):
            mark_cancelled(job_id)
            return

        bad_files = await asyncio.to_thread(
            verify_package,
            str(staging),
            on_progress=lambda p: update_progress(job_id, 40 + int(p * 0.5)),
            is_cancelled=lambda: is_cancel_requested(job_id),
        )
        if is_cancel_requested(job_id):
            mark_cancelled(job_id)
            return
        if bad_files:
            raise PackageCorruptError(bad_files)

        check_staging_schema(str(staging / "library.db"))
        _checkpoint_wal_before_backup(data_dir / "library.db")
        backup_path = backup_before_swap(str(data_dir))

        if is_cancel_requested(job_id):
            mark_cancelled(job_id)
            return

        update_progress(job_id, 95)
        with swap_guard(job_id):
            snapshot = export_job(job_id)
            swap_in(str(staging), str(data_dir))
            restore_job(snapshot)

        mark_completed(
            job_id,
            {
                "backup_path": backup_path,
                "restart_required": False,
            },
        )
    except Exception as exc:
        mark_failed(job_id, to_error_payload(exc))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
