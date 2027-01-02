"""Schema version guard and pre-swap SQLite backup adapter (PDC-10 integration)."""

from pathlib import Path
import shutil
import sqlite3
import time

try:
    from app.db import SCHEMA_VERSION
except ImportError:
    SCHEMA_VERSION = 1

from .domain import BackupFailedError, PackageInvalidError, SchemaTooNewError


def check_staging_schema(staging_db_path: str) -> None:
    """Ensure the staged SQLite database schema version is supported."""
    db_file = Path(staging_db_path)
    if not db_file.is_file():
        raise PackageInvalidError("library.db wajib ada dalam package")

    conn = sqlite3.connect(db_file)
    try:
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()

    db_version = int(row[0]) if row else 0
    if db_version > SCHEMA_VERSION:
        raise SchemaTooNewError(
            f"Schema DB ({db_version}) lebih baru dari versi didukung ({SCHEMA_VERSION})."
        )


def backup_before_swap(data_dir: str) -> str | None:
    """Create a timestamped snapshot of library.db in data/backups/ before swap."""
    db_path = Path(data_dir) / "library.db"
    if not db_path.exists():
        return None

    try:
        backups_dir = Path(data_dir) / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        dest_path = backups_dir / f"library-{timestamp}.db"
        shutil.copy2(db_path, dest_path)
        return str(dest_path)
    except OSError as exc:
        raise BackupFailedError(f"Backup sebelum swap gagal: {exc}") from exc
