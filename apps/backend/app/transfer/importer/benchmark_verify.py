"""Benchmark nyata verify_package pada 1, 2, dan 4 core (PDC9-09).

Kompatibel dengan kontrak measure_speedup(target_fn, dataset, worker_counts=(1, 2, 4))
milik PDC-11 di apps/backend/benchmarks/run_benchmark.py.
"""

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import tempfile
import time

from app.transfer.importer.verify_fs import verify_package

try:
    from benchmarks.run_benchmark import measure_speedup as _pdc11_measure_speedup
except Exception:
    _pdc11_measure_speedup = None


def bench_verify(dataset: str | Path, workers: int = 1) -> list[str]:
    """Wrapper kompatibel measure_speedup(target_fn, dataset, workers=n)."""
    bad_files = verify_package(str(dataset), workers=workers)
    if bad_files:
        raise RuntimeError(f"Dataset benchmark korup: {bad_files[:5]}")
    return bad_files


def _fallback_measure_speedup(
    target_fn: Callable,
    dataset: str | Path,
    worker_counts: tuple[int, ...] = (1, 2, 4),
) -> dict[int, dict[str, float]]:
    results: dict[int, dict[str, float]] = {}
    baseline: float | None = None
    for count in worker_counts:
        start = time.perf_counter()
        target_fn(dataset, workers=count)
        elapsed = time.perf_counter() - start
        if baseline is None:
            baseline = elapsed
        results[count] = {
            "seconds": round(elapsed, 3),
            "speedup": round(baseline / elapsed, 2),
        }
    return results


def run_measure_speedup(
    target_fn: Callable,
    dataset: str | Path,
    worker_counts: tuple[int, ...] = (1, 2, 4),
) -> dict[int, dict[str, float]]:
    """Pakai measure_speedup() PDC-11 jika sudah tersedia, fallback lokal jika masih stub."""
    if _pdc11_measure_speedup is not None:
        try:
            return _pdc11_measure_speedup(
                target_fn, dataset, worker_counts=worker_counts
            )
        except NotImplementedError:
            pass
    return _fallback_measure_speedup(target_fn, dataset, worker_counts=worker_counts)


def build_dummy_staging(
    staging_dir: Path,
    file_count: int = 100,
    file_size_mb: int = 4,
) -> Path:
    """Bangun dataset staging dummy konsisten berisi manifest.json + file media biner."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    media_dir = staging_dir / "media" / "originals" / "bench"
    media_dir.mkdir(parents=True, exist_ok=True)

    chunk_1mb = b"CASIO-PDC9-BENCH" * (1024 * 1024 // 16)
    manifest_entries: list[dict[str, str]] = []

    db_bytes = b"SQLite format 3\x00" + b"\x00" * (1024 * 64)
    db_path = staging_dir / "library.db"
    db_path.write_bytes(db_bytes)
    manifest_entries.append(
        {
            "path": "library.db",
            "sha256": hashlib.sha256(db_bytes).hexdigest(),
        }
    )

    for idx in range(file_count):
        rel = f"media/originals/bench/media_{idx:04d}.bin"
        target = staging_dir / rel
        digest = hashlib.sha256()
        prefix = f"file-{idx:04d}-".encode("ascii")
        with open(target, "wb") as file_obj:
            for block in range(file_size_mb):
                data = prefix + chunk_1mb[len(prefix) :] if block == 0 else chunk_1mb
                file_obj.write(data)
                digest.update(data)
        manifest_entries.append({"path": rel, "sha256": digest.hexdigest()})

    (staging_dir / "manifest.json").write_text(
        json.dumps({"files": manifest_entries}),
        encoding="utf-8",
    )
    return staging_dir


if __name__ == "__main__":  # wajib di Windows (spawn)
    FILE_COUNT = 300
    FILE_SIZE_MB = 4
    WORKER_COUNTS = (1, 2, 4)

    with tempfile.TemporaryDirectory(prefix="pdc9_bench_") as tmp_dir:
        staging = build_dummy_staging(
            Path(tmp_dir),
            file_count=FILE_COUNT,
            file_size_mb=FILE_SIZE_MB,
        )
        total_mb = FILE_COUNT * FILE_SIZE_MB
        # Warm-up OS page cache agar perbandingan 1, 2, 4 worker adil
        bench_verify(staging, workers=1)
        print(
            f"System: {platform.system()} {platform.release()} | "
            f"Logical CPUs: {os.cpu_count()}"
        )
        print(
            f"Dataset: {FILE_COUNT} media files x {FILE_SIZE_MB} MB "
            f"(~{total_mb} MB) + library.db"
        )
        RUNS = 3
        all_runs = [
            run_measure_speedup(
                bench_verify,
                str(staging),
                worker_counts=WORKER_COUNTS,
            )
            for _ in range(RUNS)
        ]
        median_seconds = {
            n: statistics.median(run[n]["seconds"] for run in all_runs)
            for n in WORKER_COUNTS
        }
        baseline = median_seconds[WORKER_COUNTS[0]]
        print(f"\nMedian dari {RUNS} kali run:")
        print("| Workers | Waktu median (detik) | Speedup | Semua run (detik) |")
        print("| --- | --- | --- | --- |")
        for n in WORKER_COUNTS:
            runs_text = ", ".join(f"{run[n]['seconds']:.3f}" for run in all_runs)
            print(
                f"| {n} | {median_seconds[n]:.3f} | "
                f"{baseline / median_seconds[n]:.2f}x | {runs_text} |"
            )
