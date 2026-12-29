import hashlib
import json
from pathlib import Path

import pytest

from app.transfer.importer.domain import PackageInvalidError
from app.transfer.importer.verify_fs import CHUNK_SIZE, hash_file, verify_package


def _create_valid_staging(staging_dir: Path, files: dict[str, bytes]) -> None:
    staging_dir.mkdir(parents=True, exist_ok=True)
    manifest_entries = []
    for rel_path, content in files.items():
        target = staging_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        manifest_entries.append(
            {
                "path": rel_path,
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    (staging_dir / "manifest.json").write_text(
        json.dumps({"files": manifest_entries}),
        encoding="utf-8",
    )


def test_hash_file_chunked_large_file(tmp_path: Path) -> None:
    payload = b"A" * CHUNK_SIZE + b"B" * (CHUNK_SIZE // 2) + b"C"
    file_path = tmp_path / "large.bin"
    file_path.write_bytes(payload)

    assert hash_file(str(file_path)) == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize("workers", [1, 2, 4])
def test_verify_package_valid_excludes_manifest(tmp_path: Path, workers: int) -> None:
    _create_valid_staging(
        tmp_path,
        {
            "library.db": b"sqlite-dummy-content",
            "media/originals/ab/foto1.jpg": b"\xff\xd8\xff\xe0foto1",
            "media/originals/cd/foto2.jpg": b"\xff\xd8\xff\xe0foto2",
            "media/thumbs/ab/foto1.jpg": b"thumb1",
        },
    )

    progress_updates: list[int] = []
    bad_files = verify_package(
        str(tmp_path),
        workers=workers,
        on_progress=progress_updates.append,
    )

    assert bad_files == []
    assert progress_updates
    assert progress_updates[-1] == 100
    assert progress_updates == sorted(progress_updates)


def test_verify_package_detects_single_byte_corruption(tmp_path: Path) -> None:
    original = bytearray(b"casio-portfolio-media-payload")
    _create_valid_staging(
        tmp_path,
        {
            "library.db": b"db-ok",
            "media/originals/ab/foto1.jpg": bytes(original),
        },
    )
    corrupted = bytearray(original)
    corrupted[5] ^= 0x01  # rusak 1 byte
    (tmp_path / "media/originals/ab/foto1.jpg").write_bytes(bytes(corrupted))

    bad_files = verify_package(str(tmp_path), workers=2)
    assert bad_files == ["media/originals/ab/foto1.jpg"]


def test_verify_package_detects_missing_and_extra_files(tmp_path: Path) -> None:
    _create_valid_staging(
        tmp_path,
        {
            "library.db": b"db-ok",
            "media/originals/ab/foto1.jpg": b"foto1",
            "media/originals/ab/hilang.jpg": b"hilang",
        },
    )
    (tmp_path / "media/originals/ab/hilang.jpg").unlink()
    extra = tmp_path / "media/originals/zz/asing.jpg"
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_bytes(b"penyusup")

    bad_files = verify_package(str(tmp_path), workers=2)
    assert bad_files == [
        "media/originals/ab/hilang.jpg",
        "media/originals/zz/asing.jpg",
    ]


def test_verify_package_rejects_missing_or_corrupt_manifest(tmp_path: Path) -> None:
    with pytest.raises(PackageInvalidError):
        verify_package(str(tmp_path))

    (tmp_path / "manifest.json").write_text("{not-json", encoding="utf-8")
    with pytest.raises(PackageInvalidError):
        verify_package(str(tmp_path))


@pytest.mark.parametrize(
    "bad_path",
    [
        "../outside.txt",
        "media/../../outside.txt",
        "/abs/path.jpg",
        "media\\windows\\slash.jpg",
        "C:/secret.txt",
    ],
)
def test_verify_package_rejects_path_traversal(tmp_path: Path, bad_path: str) -> None:
    manifest = {"files": [{"path": bad_path, "sha256": "0" * 64}]}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(PackageInvalidError):
        verify_package(str(tmp_path))


def test_verify_package_supports_cancel(tmp_path: Path) -> None:
    files = {f"media/f{i:02d}.bin": bytes([i]) * 1024 for i in range(12)}
    _create_valid_staging(tmp_path, files)

    progress_updates: list[int] = []
    checks = 0

    def cancel_after_first() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    result = verify_package(
        str(tmp_path),
        workers=2,
        on_progress=progress_updates.append,
        is_cancelled=cancel_after_first,
    )

    assert result == []
    assert len(progress_updates) < len(files)
