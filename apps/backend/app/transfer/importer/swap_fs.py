import os
import shutil
import sqlite3
import time
from pathlib import Path

from .domain import SwapFailedError


def _checkpoint_wal(db_path: Path) -> None:
    if not db_path.exists():
        return
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()


def _rename_with_retry(
    src: Path,
    dst: Path,
    retries: int = 5,
    delay: float = 0.1,
) -> None:
    for attempt in range(retries):
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay)


def _preserve_backups(backup_dir: Path, data_dir: Path) -> None:
    old_backups = backup_dir / "backups"
    if not old_backups.is_dir():
        return
    new_backups = data_dir / "backups"
    new_backups.mkdir(parents=True, exist_ok=True)
    for item in old_backups.iterdir():
        if item.is_file():
            dest = new_backups / item.name
            if not dest.exists():
                shutil.copy2(item, dest)


def swap_in(staging_dir: str, data_dir: str) -> None:
    staging = Path(staging_dir).resolve()
    data = Path(data_dir).resolve()
    backup = data.parent / f"{data.name}.bak"

    if not staging.exists():
        raise SwapFailedError(f"Folder staging tidak ditemukan: {staging}")
    if backup.exists():
        raise SwapFailedError(
            "Backup lama masih ada. Jalankan recover_data() sebelum melakukan swap."
        )

    _checkpoint_wal(data / "library.db")

    had_data = data.exists()
    if had_data:
        try:
            _rename_with_retry(data, backup)
        except OSError as exc:
            raise SwapFailedError(
                f"Gagal memindahkan data lama ke backup: {exc}"
            ) from exc

    try:
        _rename_with_retry(staging, data)
    except OSError as exc:
        if had_data and backup.exists():
            _rename_with_retry(backup, data)
        raise SwapFailedError(f"Swap gagal, data lama dikembalikan: {exc}") from exc

    if had_data and backup.exists():
        _preserve_backups(backup, data)
        shutil.rmtree(backup, ignore_errors=True)


def recover_data(data_dir: str) -> None:
    data = Path(data_dir).resolve()
    backup = data.parent / f"{data.name}.bak"
    if not backup.exists():
        return

    if data.exists():
        archived = data.parent / f"{data.name}.bak-{int(time.time())}"
        _rename_with_retry(backup, archived)
    else:
        _rename_with_retry(backup, data)
