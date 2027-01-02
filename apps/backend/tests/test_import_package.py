"""Tes integrasi PDC-9 dengan database dan package yang seluruhnya sementara."""

import asyncio
import hashlib
import json
import sqlite3
import threading
import time
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.transfer.importer import job_adapter, stage_fs, swap_fs, use_case
from app.transfer.importer.domain import BackupFailedError
from app.transfer.importer.verify_fs import verify_package
from package_factory import make_dummy_db, make_package


MEDIA_PATH = "media/originals/ab/foto.jpg"
EXTRA_PATH = "media/originals/extra.bin"
TIMEOUT_SECONDS = 30


@pytest.fixture
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Pisahkan data dan state job untuk setiap test, termasuk di Windows."""
    data_dir = tmp_path / "data"
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "library.db")
    job_adapter.reset_fallback_state()
    yield data_dir
    job_adapter.reset_fallback_state()


@pytest.fixture
def old_data(isolated_data: Path) -> Path:
    isolated_data.mkdir()
    make_dummy_db(isolated_data / "library.db")
    with closing(sqlite3.connect(isolated_data / "library.db")) as conn:
        conn.execute(
            "INSERT INTO activities (id, type, title, date) VALUES (?, ?, ?, ?)",
            ("old-id", "training", "Data lama", "2026-01-01"),
        )
        conn.commit()
    media = isolated_data / "media/originals/old/photo.bin"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"old media content\x00")
    (isolated_data / "empty-dir").mkdir()
    return isolated_data


def snapshot_tree(root: Path) -> dict[str, bytes | None]:
    """Catat setiap direktori dan isi setiap file, termasuk direktori kosong."""
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in root.rglob("*")
    }


def create_package(tmp_path: Path, **options: object) -> tuple[Path, dict[str, bytes]]:
    files = {
        "library.db": make_dummy_db(tmp_path / "new-library.db"),
        MEDIA_PATH: b"new media content\x00",
        "media/originals/cd/second.bin": b"second file",
    }
    package = tmp_path / "test.portfolioorg"
    make_package(package, files, **options)
    return package, files


def run_job(package: Path) -> dict:
    job_id = job_adapter.create_job(use_case.JOB_TYPE)
    asyncio.run(
        asyncio.wait_for(use_case.run_import(job_id, str(package)), TIMEOUT_SECONDS)
    )
    return job_adapter.get_job(job_id)


def assert_no_staging(data_dir: Path) -> None:
    assert list(data_dir.parent.glob(".staging-*")) == []
    assert not data_dir.with_name(data_dir.name + ".bak").exists()


def test_corruption_fixture_changes_exactly_one_byte(tmp_path: Path) -> None:
    package, files = create_package(tmp_path, corrupt=MEDIA_PATH)
    with zipfile.ZipFile(package) as archive:
        assert archive.testzip() is None
        actual = archive.read(MEDIA_PATH)
        entries = json.loads(archive.read("manifest.json"))["files"]
    original = files[MEDIA_PATH]
    assert len(actual) == len(original)
    assert sum(left != right for left, right in zip(actual, original)) == 1
    manifest_hash = next(
        entry["sha256"] for entry in entries if entry["path"] == MEDIA_PATH
    )
    assert manifest_hash == hashlib.sha256(original).hexdigest()


@pytest.mark.parametrize("initial_state", ["absent", "empty", "populated"])
def test_valid_import_and_backup(
    tmp_path: Path,
    isolated_data: Path,
    request: pytest.FixtureRequest,
    initial_state: str,
) -> None:
    data_dir = (
        request.getfixturevalue("old_data")
        if initial_state == "populated"
        else isolated_data
    )
    if initial_state == "empty":
        data_dir.mkdir()
    before = snapshot_tree(data_dir)
    package, files = create_package(tmp_path)

    job = run_job(package)

    assert job["status"] == "completed", job["error"]
    assert job["progress"] == 100
    assert job["error"] is None
    for name, contents in files.items():
        assert (data_dir / name).read_bytes() == contents
    assert not (data_dir / "media/originals/old/photo.bin").exists()
    backup_path = job["result"]["backup_path"]
    if initial_state == "populated":
        assert backup_path is not None
        backup = Path(backup_path)
        assert backup.parent == data_dir / "backups"
        assert backup.read_bytes() == before["library.db"]
    else:
        assert backup_path is None
    assert_no_staging(data_dir)


@pytest.mark.parametrize(
    ("options", "expected_code", "bad_path"),
    [
        ({"corrupt": MEDIA_PATH}, "PACKAGE_CORRUPT", MEDIA_PATH),
        ({"missing": MEDIA_PATH}, "PACKAGE_CORRUPT", MEDIA_PATH),
        ({"extra": {EXTRA_PATH: b"unlisted"}}, "PACKAGE_CORRUPT", EXTRA_PATH),
        ({"zip_slip": True}, "PACKAGE_INVALID", None),
    ],
    ids=["one-byte-corrupt", "missing", "extra", "zip-slip"],
)
def test_invalid_package_preserves_every_old_file(
    tmp_path: Path,
    old_data: Path,
    options: dict,
    expected_code: str,
    bad_path: str | None,
) -> None:
    before = snapshot_tree(old_data)
    package, _ = create_package(tmp_path, **options)

    job = run_job(package)

    assert job["status"] == "failed", job
    assert job["error"]["code"] == expected_code
    if bad_path:
        assert bad_path in job["error"]["details"]["bad_files"]
    assert snapshot_tree(old_data) == before
    assert not (tmp_path / "zip-slip-probe.txt").exists()
    assert_no_staging(old_data)


def test_newer_schema_preserves_old_data(tmp_path: Path, old_data: Path) -> None:
    before = snapshot_tree(old_data)
    new_db = make_dummy_db(tmp_path / "new-library.db", db.SCHEMA_VERSION + 1)
    package = tmp_path / "new-schema.portfolioorg"
    make_package(package, {"library.db": new_db, MEDIA_PATH: b"media"})

    job = run_job(package)

    assert job["status"] == "failed", job
    assert job["error"]["code"] == "SCHEMA_TOO_NEW"
    assert snapshot_tree(old_data) == before
    assert_no_staging(old_data)


def test_package_without_required_database_preserves_old_data(
    tmp_path: Path, old_data: Path
) -> None:
    """Package tanpa snapshot library.db bukan package valid menurut SPEC §5."""
    before = snapshot_tree(old_data)
    package = tmp_path / "missing-database.portfolioorg"
    make_package(package, {MEDIA_PATH: b"media without database"})

    job = run_job(package)
    backup_path = (job.get("result") or {}).get("backup_path")
    backup_matches = bool(
        backup_path
        and Path(backup_path).is_file()
        and Path(backup_path).read_bytes() == before["library.db"]
    )

    assert job["status"] == "failed", (
        f"Package tanpa library.db diterima: {job}; "
        f"database lama masih ada: {(old_data / 'library.db').exists()}; "
        "media lama masih ada: "
        f"{(old_data / 'media/originals/old/photo.bin').exists()}; "
        f"backup database cocok: {backup_matches}"
    )
    assert job["error"]["code"] == "PACKAGE_INVALID"
    assert snapshot_tree(old_data) == before
    assert_no_staging(old_data)


def test_backup_failure_prevents_swap(
    tmp_path: Path, old_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = snapshot_tree(old_data)
    package, _ = create_package(tmp_path)

    def fail_backup(_data_dir: str) -> str:
        raise BackupFailedError("injected backup failure")

    monkeypatch.setattr(use_case, "backup_before_swap", fail_backup)
    job = run_job(package)

    assert job["status"] == "failed", job
    assert job["error"]["code"] == "BACKUP_FAILED"
    assert snapshot_tree(old_data) == before
    assert_no_staging(old_data)


def test_cancel_after_backup_prevents_swap(
    tmp_path: Path, old_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = snapshot_tree(old_data)
    package, _ = create_package(tmp_path)
    job_id = job_adapter.create_job(use_case.JOB_TYPE)
    original_backup = use_case.backup_before_swap
    original_swap = use_case.swap_in
    swap_calls: list[tuple[str, str]] = []

    def backup_then_cancel(data_dir: str) -> str | None:
        backup_path = original_backup(data_dir)
        job_adapter.request_cancel(job_id)
        return backup_path

    def record_swap(staging_dir: str, data_dir: str) -> None:
        swap_calls.append((staging_dir, data_dir))
        original_swap(staging_dir, data_dir)

    monkeypatch.setattr(use_case, "backup_before_swap", backup_then_cancel)
    monkeypatch.setattr(use_case, "swap_in", record_swap)
    asyncio.run(
        asyncio.wait_for(use_case.run_import(job_id, str(package)), TIMEOUT_SECONDS)
    )

    assert job_adapter.get_job(job_id)["status"] == "cancelled"
    assert swap_calls == []
    after = snapshot_tree(old_data)
    backup_files = [name for name in after if name.startswith("backups/")]
    assert len(backup_files) == 1
    assert after.pop(backup_files[0]) == before["library.db"]
    assert after.pop("backups") is None
    assert after == before
    assert_no_staging(old_data)


def test_backup_is_created_before_data_directory_rename(
    tmp_path: Path, old_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = snapshot_tree(old_data)
    package, _ = create_package(tmp_path)
    original_backup = use_case.backup_before_swap
    original_rename = swap_fs.os.rename
    events: list[str] = []

    def observe_backup(data_dir: str) -> str | None:
        backup = original_backup(data_dir)
        assert backup is not None
        assert Path(backup).read_bytes() == before["library.db"]
        events.append("backup")
        return backup

    def observe_rename(source: Path, destination: Path) -> None:
        events.append("rename")
        original_rename(source, destination)

    monkeypatch.setattr(use_case, "backup_before_swap", observe_backup)
    monkeypatch.setattr(swap_fs.os, "rename", observe_rename)
    job = run_job(package)

    assert job["status"] == "completed", job["error"]
    assert events == ["backup", "rename", "rename"]
    assert_no_staging(old_data)


def test_rename_failure_rolls_back_old_data(
    tmp_path: Path, old_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = snapshot_tree(old_data)
    package, _ = create_package(tmp_path)
    original_rename = swap_fs.os.rename
    calls: list[tuple[Path, Path]] = []

    def fail_staging_rename(source: Path, destination: Path) -> None:
        source, destination = Path(source), Path(destination)
        calls.append((source, destination))
        if source.name.startswith(".staging-") and destination == old_data:
            raise OSError("injected staging rename failure")
        original_rename(source, destination)

    monkeypatch.setattr(swap_fs.os, "rename", fail_staging_rename)
    job = run_job(package)

    assert job["status"] == "failed", job
    assert job["error"]["code"] == "SWAP_FAILED"
    assert len(calls) == 3
    assert calls[0][0] == old_data
    assert calls[1][0].name.startswith(".staging-")
    assert calls[2][1] == old_data
    after = snapshot_tree(old_data)
    backup_files = [name for name in after if name.startswith("backups/")]
    assert len(backup_files) == 1
    assert after.pop(backup_files[0]) == before["library.db"]
    assert after.pop("backups") is None
    assert after == before
    assert_no_staging(old_data)


@pytest.mark.parametrize("phase", ["stage", "verify"])
def test_cancel_during_processing_preserves_old_data(
    tmp_path: Path, old_data: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    before = snapshot_tree(old_data)
    package, _ = create_package(tmp_path)
    job_id = job_adapter.create_job(use_case.JOB_TYPE)
    function_name = "stage_package" if phase == "stage" else "verify_package"
    original = getattr(use_case, function_name)
    progress_seen: list[int] = []

    def with_cancel(*args: object, **kwargs: object) -> object:
        on_progress = kwargs["on_progress"]
        if phase == "verify":
            # Satu worker menghindari worker lain masih memegang file saat test
            # memeriksa cleanup; konsistensi multi-worker diuji secara terpisah.
            kwargs["workers"] = 1

        def cancel_on_progress(percent: int) -> None:
            progress_seen.append(percent)
            on_progress(percent)
            job_adapter.request_cancel(job_id)

        kwargs["on_progress"] = cancel_on_progress
        return original(*args, **kwargs)

    monkeypatch.setattr(use_case, function_name, with_cancel)
    asyncio.run(
        asyncio.wait_for(use_case.run_import(job_id, str(package)), TIMEOUT_SECONDS)
    )

    assert progress_seen
    assert job_adapter.get_job(job_id)["status"] == "cancelled"
    assert snapshot_tree(old_data) == before
    assert_no_staging(old_data)


@pytest.mark.parametrize("workers", [1, 2, 4])
@pytest.mark.parametrize("corrupted", [False, True], ids=["valid", "corrupt"])
def test_verifier_consistent_across_worker_counts(
    tmp_path: Path, workers: int, corrupted: bool
) -> None:
    options = {"corrupt": MEDIA_PATH} if corrupted else {}
    package, _ = create_package(tmp_path, **options)
    staging = tmp_path / "staging"
    stage_fs.stage_package(str(package), str(staging))

    bad_files = verify_package(str(staging), workers=workers)

    assert bad_files == ([MEDIA_PATH] if corrupted else [])


def test_use_case_reports_progress_by_phase(
    tmp_path: Path, isolated_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, _ = create_package(tmp_path)
    updates: list[int] = []
    original_update = use_case.update_progress

    def record_progress(job_id: str, percent: int, message: str | None = None) -> None:
        updates.append(percent)
        original_update(job_id, percent, message)

    monkeypatch.setattr(use_case, "update_progress", record_progress)
    job = run_job(package)

    assert job["status"] == "completed", job["error"]
    assert updates == sorted(updates)
    assert any(0 < progress <= 40 for progress in updates)
    assert any(40 < progress <= 90 for progress in updates)
    assert 95 in updates
    assert all(0 <= progress <= 100 for progress in updates)
    assert job["progress"] == 100
    assert_no_staging(isolated_data)


def test_http_import_accepts_job_and_progresses(
    tmp_path: Path, isolated_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, files = create_package(tmp_path)
    updates: list[int] = []
    original_update = use_case.update_progress

    def record_progress(job_id: str, percent: int, message: str | None = None) -> None:
        updates.append(percent)
        original_update(job_id, percent, message)

    monkeypatch.setattr(use_case, "update_progress", record_progress)
    with TestClient(app) as client:
        response = client.post("/transfer/import", json={"package_path": str(package)})
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            job = job_adapter.get_job(job_id)
            if job["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        else:
            pytest.fail("Job import tidak selesai dalam batas waktu")

    assert job["status"] == "completed", job["error"]
    assert updates and updates == sorted(updates)
    assert all(0 <= progress <= 100 for progress in updates)
    assert job["progress"] == 100
    assert (isolated_data / MEDIA_PATH).read_bytes() == files[MEDIA_PATH]
    assert_no_staging(isolated_data)


def test_empty_http_request_is_rejected(isolated_data: Path) -> None:
    with TestClient(app) as client:
        before = snapshot_tree(isolated_data)
        response = client.post("/transfer/import", json={})
        assert snapshot_tree(isolated_data) == before
    assert 400 <= response.status_code < 500


def test_http_returns_202_for_job(isolated_data: Path, tmp_path: Path) -> None:
    missing_package = tmp_path / "missing.portfolioorg"
    with TestClient(app) as client:
        response = client.post(
            "/transfer/import", json={"package_path": str(missing_package)}
        )
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            job = job_adapter.get_job(job_id)
            if job["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        else:
            pytest.fail("Job import tidak selesai dalam batas waktu")
    assert job["status"] == "failed"
    assert job["error"]["code"] == "PACKAGE_INVALID"
    assert_no_staging(isolated_data)


def test_http_returns_before_staging_finishes(
    tmp_path: Path, isolated_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, _ = create_package(tmp_path)
    entered = threading.Event()
    release = threading.Event()
    original_stage = use_case.stage_package

    def pause_stage(*args: object, **kwargs: object) -> None:
        entered.set()
        if not release.wait(TIMEOUT_SECONDS):
            raise TimeoutError("Test tidak melanjutkan staging tepat waktu")
        original_stage(*args, **kwargs)

    monkeypatch.setattr(use_case, "stage_package", pause_stage)
    with TestClient(app) as client:
        try:
            response = client.post(
                "/transfer/import", json={"package_path": str(package)}
            )
            assert response.status_code == 202
            job_id = response.json()["job_id"]
            assert entered.wait(TIMEOUT_SECONDS)
            assert job_adapter.get_job(job_id)["status"] in {"queued", "running"}
        finally:
            release.set()

        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            job = job_adapter.get_job(job_id)
            if job["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        else:
            pytest.fail("Job tidak selesai setelah staging dilanjutkan")
    assert_no_staging(isolated_data)


def test_http_job_polling_and_cancellation(
    tmp_path: Path, old_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = app.openapi()["paths"]
    jobs_path = next(
        (path for path in ("/jobs/{job_id}", "/jobs/{id}") if path in paths),
        None,
    )
    if jobs_path is None or jobs_path + "/cancel" not in paths:
        pytest.skip("BLOCKED: router polling/cancel PDC-7 belum terdaftar")
    package, _ = create_package(tmp_path)
    entered = threading.Event()
    release = threading.Event()
    original_stage = use_case.stage_package

    def pause_after_progress(*args: object, **kwargs: object) -> None:
        on_progress = kwargs["on_progress"]

        def pause(percent: int) -> None:
            on_progress(percent)
            entered.set()
            if not release.wait(TIMEOUT_SECONDS):
                raise TimeoutError("Test tidak melanjutkan staging tepat waktu")

        kwargs["on_progress"] = pause
        original_stage(*args, **kwargs)

    monkeypatch.setattr(use_case, "stage_package", pause_after_progress)
    with TestClient(app) as client:
        # Startup aplikasi boleh menginisialisasi DB; bandingkan setelah startup
        # agar perubahan itu tidak salah dianggap efek dari request import.
        before = snapshot_tree(old_data)
        try:
            response = client.post(
                "/transfer/import", json={"package_path": str(package)}
            )
            assert response.status_code == 202
            job_id = response.json()["job_id"]
            assert entered.wait(TIMEOUT_SECONDS)
            status_path = jobs_path.replace("{job_id}", job_id).replace("{id}", job_id)
            status_response = client.get(status_path)
            assert status_response.status_code == 200
            status = status_response.json()
            assert status["status"] == "running"
            assert 0 < status["progress"] < 100
            cancelled = client.post(status_path + "/cancel")
            assert 200 <= cancelled.status_code < 300
        finally:
            release.set()

        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            status_response = client.get(status_path)
            assert status_response.status_code == 200
            status = status_response.json()
            if status["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        else:
            pytest.fail("Job tidak mencapai status terminal dalam batas waktu")
    assert status["status"] == "cancelled"
    assert snapshot_tree(old_data) == before
    assert_no_staging(old_data)
