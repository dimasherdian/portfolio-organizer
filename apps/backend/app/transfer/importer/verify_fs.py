from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path

from .domain import PackageInvalidError, validate_manifest

CHUNK_SIZE = 1024 * 1024


def hash_file(path: str) -> str:
    """Hitung SHA-256 file per chunk 1 MB (level modul agar aman di Windows spawn)."""
    digest = hashlib.sha256()
    with open(path, "rb") as file_obj:
        while chunk := file_obj.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def verify_package(
    staging_dir: str,
    workers: int = 4,
    on_progress: Callable[[int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[str]:
    """Verifikasi checksum 100% file di staging_dir terhadap manifest.json."""
    if workers < 1:
        raise ValueError("workers harus >= 1")

    root = Path(staging_dir).resolve()
    if not root.is_dir():
        raise PackageInvalidError(f"Folder staging tidak ditemukan: {staging_dir}")

    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise PackageInvalidError("manifest.json tidak ditemukan")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageInvalidError(f"manifest.json tidak valid: {exc}") from exc

    expected = validate_manifest(manifest)

    actual = {
        file_path.relative_to(root).as_posix()
        for file_path in root.rglob("*")
        if file_path.is_file()
    }
    actual.discard("manifest.json")

    bad: set[str] = set(expected) ^ actual
    present = sorted(set(expected) & actual)

    if is_cancelled and is_cancelled():
        return []

    total = len(present)
    if total == 0:
        if on_progress:
            on_progress(100)
        return sorted(bad)

    if workers == 1 or total == 1:
        for index, rel_path in enumerate(present, 1):
            if is_cancelled and is_cancelled():
                return []
            if hash_file(str(root / rel_path)) != expected[rel_path]:
                bad.add(rel_path)
            if on_progress:
                on_progress(int(index * 100 / total))
        return sorted(bad)

    pool = ProcessPoolExecutor(max_workers=min(workers, total))
    cancelled = False
    try:
        future_to_rel = {
            pool.submit(hash_file, str(root / rel_path)): rel_path
            for rel_path in present
        }
        completed = 0
        for future in as_completed(future_to_rel):
            if is_cancelled and is_cancelled():
                cancelled = True
                return []
            rel_path = future_to_rel[future]
            if future.result() != expected[rel_path]:
                bad.add(rel_path)
            completed += 1
            if on_progress:
                on_progress(int(completed * 100 / total))
    finally:
        pool.shutdown(wait=not cancelled, cancel_futures=cancelled)

    return sorted(bad)
