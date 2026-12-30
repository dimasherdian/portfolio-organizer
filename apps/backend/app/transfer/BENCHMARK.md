# Benchmark `verify_package()` — PDC-9 (Import Package)

Hasil pengukuran nyata `verify_package()` pada 1, 2, dan 4 core memakai wrapper `bench_verify(dataset, workers=n)` di `apps/backend/app/transfer/importer/benchmark_verify.py`. Wrapper ini kompatibel dengan kontrak `measure_speedup(target_fn, dataset, worker_counts=(1, 2, 4))` milik PDC-11 (memakai fallback lokal selama `run_benchmark.py` PDC-11 masih stub).

## Spesifikasi Mesin Uji
- **CPU**: Intel Core i5-4690 @ 3.50 GHz (4 core fisik / 4 thread)
- **RAM**: 16 GB
- **OS**: Windows 10 Pro (build 19045), `multiprocessing` mode `spawn`; Windows Defender real-time protection aktif
- **Storage**: SSD EYOTA-512GB + HDD ST500DM009-2F110A
- **Python**: 3.11.9

## Dataset & Metodologi
- **Dataset dummy konsisten**: 300 file biner x 4 MB (~1.200 MB) + `library.db` (64 KB) + `manifest.json`. Dibuat sekali di folder sementara, dipakai ulang untuk semua jumlah worker, lalu dihapus otomatis setelah script selesai.
- **Warm-up**: satu kali verifikasi sebelum pengukuran agar OS page cache seragam.
- **Pengulangan**: tiap konfigurasi dijalankan 3 kali, laporan memakai **median**.
- **Reproduksi** (dari `apps/backend`):
  ```powershell
  .\.venv\Scripts\python.exe -m app.transfer.importer.benchmark_verify
  ```

## Hasil (median dari 3 run)

| Workers | Waktu median (detik) | Throughput (~MB/s) | Speedup | Ketiga run (detik) |
| :--- | :---: | :---: | :---: | :--- |
| 1 | 4.030 | 298 | 1.00x | 4.027, 4.144, 4.030 |
| 2 | 2.480 | 484 | 1.63x | 2.639, 2.480, 2.422 |
| 4 | 1.911 | 628 | 2.11x | 1.784, 1.911, 2.052 |

## Pengaruh Windows Defender (diuji langsung)
Pengujian diulang dengan **Real-time protection dimatikan** (status terverifikasi `RealTimeProtectionEnabled : False`), dengan dataset dan metode median 3 run yang sama:

| Kondisi | 1 worker | 2 worker | 4 worker | Speedup 4 worker |
| :--- | :---: | :---: | :---: | :---: |
| Defender aktif | 4.030 s | 2.480 s | 1.911 s | 2.11x |
| Defender mati | 4.008 s | 2.385 s | 1.854 s | 2.16x |

Selisihnya masih dalam rentang variasi antar run, jadi **Defender bukan penyebab utama** speedup di bawah 4x. Defender hanya memperlambat start proses (sekitar 0,5 detik menjadi 0,25-0,4 detik per pemanggilan). Real-time protection sudah dinyalakan kembali setelah pengujian. Angka dengan Defender aktif adalah yang paling mewakili komputer staf CASIO.

## Analisis
**Kenapa tidak 4x?** Penyebabnya terbagi antara faktor yang sudah diuji langsung dan yang masih dugaan:
- **Biaya start proses (sudah diuji).** Membuat pool pada Windows (`spawn`) memakan sekitar 0,5-0,7 detik per pemanggilan dengan Defender aktif (0,25-0,4 detik dengan Defender mati), dan waktu ini ikut terhitung di pengukuran. Pada dataset 1,2 GB, overhead itu sekitar seperlima sampai sepertiga dari total waktu 4 worker.
- **Bukan hanya soal spawn (sudah diuji).** Dengan thread (tanpa spawn) 4 worker hanya mencapai sekitar 2,8x, dan dengan pool yang sudah hangat sekitar 2,5x. Jadi ada pembatas bersama yang ikut menahan.
- **Bukan karena Defender (sudah diuji).** Mematikan antivirus real-time tidak mengubah hasil secara berarti (lihat bagian di atas).
- **Faktor lain yang belum diuji:** tanpa spawn dan tanpa Defender pun, 4 core hanya mencapai sekitar 2,7x (pool hangat) dan 2,9x (thread). Dugaan terkuat ada di jalur baca file Windows atau bandwidth memori bersama, tetapi bagian ini belum diisolasi.
- **Batas CPU murni** hashing SHA-256 pada mesin ini sekitar 441 MB/s per core (tanpa membaca file). Throughput 1 worker (298 MB/s) lebih rendah karena membaca file ikut dihitung.

**Variasi antar run.** Run tunggal bisa meleset cukup jauh. Pada percobaan lain, pekerjaan 1 worker yang identik terukur 3,97 detik dan 5,81 detik. Karena itu laporan memakai median 3 run. Pada dataset yang lebih kecil (600 MB) speedup 4 worker bahkan tidak lebih baik dari 2 worker karena biaya start proses mendominasi.

## Kaitan dengan skala acuan (`SPEC.md` §2, ~30.000 media)
Proyeksi ini memakai **asumsi** rata-rata 2 MB per file media (angka ini tidak ada di SPEC), jadi total sekitar 60 GB, dan mengekstrapolasi throughput di atas:

| Workers | Estimasi waktu verifikasi |
| :--- | :--- |
| 1 | ~201 detik (~3 menit 21 detik) |
| 2 | ~124 detik (~2 menit 4 detik) |
| 4 | ~96 detik (~1 menit 36 detik) |

Catatan: ekstrapolasi ini mengasumsikan throughput tetap. Pada data sebesar itu cache OS tidak lagi menampung semua file, jadi kecepatan disk akan ikut menentukan dan hasil nyata bisa berbeda. Verifikasi tetap berjalan sebagai job async (PDC-7) sehingga UI Electron tidak terblokir.
