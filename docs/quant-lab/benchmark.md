# Benchmark Quant Lab

Data sintetis; `python bench_lab.py bench` di `server/`. Python = `DICKMOVE_RUST_ENGINE=0`.
Baris "proses anak utuh" adalah waktu nyata satu percobaan (start interpreter + impor + hitung); baris "hitung saja" tidak memuat start proses.

CPU arm (12 core), macOS-27.3-arm64-arm-64bit, Python 3.9.6, numpy 2.0.2, pandas 2.3.3, seed data 11, seed bootstrap 1729, 3 warmup + 20 ukur

| M1 | Ukuran | Jalur | median s | p95 s | run pertama s | peak RSS MB |
|---|---|---|---|---|---|---|
| 100000 | proses anak utuh (yang dirasakan pengguna) | Python | 0.3084 | 0.3112 | - | - |
| 100000 | hitung saja, proses sudah hangat | Python | 0.0356 | 0.0381 | 0.110 | 301 |
| 100000 | proses anak utuh (yang dirasakan pengguna) | Rust release | 0.2296 | 0.2402 | - | - |
| 100000 | hitung saja, proses sudah hangat | Rust release | 0.0105 | 0.0107 | 0.014 | 96 |
| 100000 | detektor | python | 0.0017 | 0.0017 | - | - |
| 100000 | detektor | rust | 0.0002 | 0.0002 | - | - |
| 100000 | bootstrap B=10000, 74 hari | python | 0.0048 | 0.0048 | - | - |
| 100000 | bootstrap B=10000, 74 hari | rust | 0.0003 | 0.0003 | - | - |
| 1000000 | proses anak utuh (yang dirasakan pengguna) | Python | 0.6674 | 0.6750 | - | - |
| 1000000 | hitung saja, proses sudah hangat | Python | 0.3817 | 0.3887 | 0.445 | 1946 |
| 1000000 | proses anak utuh (yang dirasakan pengguna) | Rust release | 0.3321 | 0.3356 | - | - |
| 1000000 | hitung saja, proses sudah hangat | Rust release | 0.1032 | 0.1075 | 0.110 | 153 |
| 1000000 | detektor | python | 0.0182 | 0.0194 | - | - |
| 1000000 | detektor | rust | 0.0021 | 0.0021 | - | - |
| 1000000 | bootstrap B=10000, 788 hari | python | 0.0519 | 0.0521 | - | - |
| 1000000 | bootstrap B=10000, 788 hari | rust | 0.0029 | 0.0030 | - | - |

- 100000 M1: paritas percobaan LULUS (beda float terbesar 0.0e+00; 221 event, 250 sweep detektor). Python/Rust 3.39x hitung saja, 1.34x proses utuh. Pencatatan event: median +2.6%, RSS +0.6% dibanding tanpa. 437 byte/event, serialisasi 0.000 s. Median per bagian (Rust): load 0.003 s, detect 0.000 s, broker 0.006 s, bootstrap 0.001 s.
- 1000000 M1: paritas percobaan LULUS (beda float terbesar 0.0e+00; 2614 event, 2347 sweep detektor). Python/Rust 3.70x hitung saja, 2.01x proses utuh. Pencatatan event: median +1.0%, RSS +3.1% dibanding tanpa. 417 byte/event, serialisasi 0.004 s. Median per bagian (Rust): load 0.024 s, detect 0.005 s, broker 0.062 s, bootstrap 0.004 s.
