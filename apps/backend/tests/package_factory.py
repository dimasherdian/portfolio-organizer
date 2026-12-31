"""Buat database dan package tiruan untuk pengujian import yang terisolasi.

Pemanggil harus memberikan path di direktori sementara milik pengujian.
"""

import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath


def make_dummy_db(db_path: Path, schema_version: int = 1) -> bytes:
    """Buat SQLite baru dengan schema aplikasi dan kembalikan isi file-nya.

    File yang sudah ada tidak ditimpa. Koneksi ditutup sebelum file dibaca,
    termasuk pada Windows yang tidak mengizinkan file terbuka dipindahkan.
    """
    schema_path = Path(__file__).resolve().parents[1] / "app/models/schema.sql"
    schema = schema_path.read_text(encoding="utf-8")
    db_path.touch(exist_ok=False)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.executescript(schema)
        connection.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            ("schema_version", str(schema_version)),
        )
        connection.commit()
    return db_path.read_bytes()


def _package_path(path: str) -> str:
    """Normalisasi separator dan tolak nama yang tidak aman atau ambigu."""
    normalized = path.replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or any(part in ("", ".", "..") for part in parts)
        or ":" in parts[0]
        or "\x00" in normalized
        or PurePosixPath(normalized).is_absolute()
        or normalized == "manifest.json"
    ):
        raise ValueError(f"Path file package tidak valid: {path!r}")
    return normalized


def _normalize_files(files: dict[str, bytes]) -> dict[str, bytes]:
    normalized: dict[str, bytes] = {}
    for path, content in files.items():
        name = _package_path(path)
        if name in normalized:
            raise ValueError(f"Path file package duplikat: {name}")
        normalized[name] = content
    return normalized


def make_package(
    pkg_path: Path,
    files: dict[str, bytes],
    corrupt: str | None = None,
    missing: str | None = None,
    extra: dict[str, bytes] | None = None,
    zip_slip: bool = False,
) -> None:
    """Tulis ZIP .portfolioorg untuk skenario valid maupun kegagalan tertentu.

    Hash selalu berasal dari konten asli. File hilang tetap ada di manifest,
    sedangkan file ekstra dan entri traversal hanya ada di ZIP. Kerusakan
    mengubah satu byte konten, bukan merusak struktur atau CRC ZIP.
    """
    payloads = _normalize_files(files)
    extras = _normalize_files(extra or {})
    corrupt_name = _package_path(corrupt) if corrupt is not None else None
    missing_name = _package_path(missing) if missing is not None else None

    for name in (corrupt_name, missing_name):
        if name is not None and name not in payloads:
            raise ValueError(f"File skenario tidak ada dalam files: {name}")
    if corrupt_name is not None and corrupt_name == missing_name:
        raise ValueError("File yang rusak tidak boleh sekaligus dihilangkan")
    if corrupt_name is not None and not payloads[corrupt_name]:
        raise ValueError("File kosong tidak dapat dirusak tepat satu byte")
    if payloads.keys() & extras.keys():
        raise ValueError("File tambahan tidak boleh menduplikasi file manifest")

    manifest = {
        "files": [
            {"path": name, "sha256": hashlib.sha256(content).hexdigest()}
            for name, content in payloads.items()
        ]
    }
    with zipfile.ZipFile(pkg_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        for name, content in payloads.items():
            if name == missing_name:
                continue
            if name == corrupt_name:
                content = bytes([content[0] ^ 1]) + content[1:]
            archive.writestr(name, content)
        for name, content in extras.items():
            archive.writestr(name, content)
        if zip_slip:
            archive.writestr("../zip-slip-probe.txt", b"zip slip test")
