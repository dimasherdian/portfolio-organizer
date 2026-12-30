"""Safe ZIP extraction and disk-space verification for .portfolioorg packages."""

from collections.abc import Callable
from pathlib import Path
import shutil
import stat
import zipfile

from .domain import DiskFullError, PackageInvalidError


def ensure_disk_space(zf: zipfile.ZipFile, staging_dir: Path) -> None:
    """Verify that the target filesystem has enough free space for extraction."""
    needed_bytes = sum(info.file_size for info in zf.infolist())
    free_bytes = shutil.disk_usage(staging_dir.parent).free
    if needed_bytes > free_bytes:
        raise DiskFullError(needed_bytes)


def stage_package(
    package_path: str,
    staging_dir: str,
    on_progress: Callable[[int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    """Extract a .portfolioorg archive safely into staging_dir.

    Mitigates Zip Slip, symlink attacks, and absolute paths while supporting
    cancellation and progress reporting.
    """
    if not zipfile.is_zipfile(package_path):
        raise PackageInvalidError("File bukan archive zip yang valid.")

    root = Path(staging_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(package_path, mode="r") as zf:
            if "manifest.json" not in zf.namelist():
                raise PackageInvalidError("manifest.json tidak ditemukan di package.")

            ensure_disk_space(zf, root)

            infos = zf.infolist()
            total_items = max(len(infos), 1)

            for index, info in enumerate(infos, start=1):
                if is_cancelled is not None and is_cancelled():
                    return

                normalized_name = info.filename.replace("\\", "/")
                unix_mode = info.external_attr >> 16

                if stat.S_ISLNK(unix_mode):
                    raise PackageInvalidError(f"Symlink dilarang: {normalized_name}")

                first_segment = normalized_name.split("/", maxsplit=1)[0]
                if normalized_name.startswith("/") or ":" in first_segment:
                    raise PackageInvalidError(
                        f"Path absolut dilarang: {normalized_name}"
                    )

                target_path = (root / normalized_name).resolve()
                if not target_path.is_relative_to(root):
                    raise PackageInvalidError(
                        f"Path keluar staging (Zip Slip): {normalized_name}"
                    )

                if not info.is_dir():
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(target_path, "wb") as dst:
                        shutil.copyfileobj(src, dst)

                if on_progress is not None:
                    on_progress(int(index / total_items * 100))
    except zipfile.BadZipFile as exc:
        raise PackageInvalidError(f"Archive zip rusak: {exc}") from exc