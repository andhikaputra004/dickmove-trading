# Benchmark Quant Lab

Data sintetis; `python bench_lab.py bench` di `server/`. Python = `DICKMOVE_RUST_ENGINE=0`.

CPU arm (12 core), macOS-27.3-arm64-arm-64bit, Python 3.9.6, numpy 2.0.2, pandas 2.3.3, seed data 11, seed bootstrap 1729, 3 warmup + 20 ukur

| M1 | Ukuran | Jalur | median s | p95 s | dingin s | peak RSS MB |
|---|---|---|---|---|---|---|
| 100000 | percobaan utuh | Python | 0.0362 | 0.0378 | 0.094 | 290 |
| 100000 | percobaan utuh | Rust release | 0.0107 | 0.0109 | 0.013 | 95 |
| 100000 | detektor | python | 0.0017 | 0.0017 | - | - |
| 100000 | detektor | rust | 0.0002 | 0.0002 | - | - |
| 100000 | bootstrap B=10000, 74 hari | python | 0.0051 | 0.0052 | - | - |
| 100000 | bootstrap B=10000, 74 hari | rust | 0.0003 | 0.0004 | - | - |
| 1000000 | percobaan utuh | Python | 0.3825 | 0.3858 | 0.447 | 1954 |
| 1000000 | percobaan utuh | Rust release | 0.1043 | 0.1075 | 0.111 | 153 |
| 1000000 | detektor | python | 0.0181 | 0.0190 | - | - |
| 1000000 | detektor | rust | 0.0021 | 0.0022 | - | - |
| 1000000 | bootstrap B=10000, 788 hari | python | 0.0525 | 0.0527 | - | - |
| 1000000 | bootstrap B=10000, 788 hari | rust | 0.0027 | 0.0029 | - | - |

- 100000 M1: paritas percobaan LULUS (beda float terbesar 0.0e+00; 221 event, 250 sweep detektor). Python/Rust 3.39x. Pencatatan event: median +1.1%, RSS +0.6% dibanding tanpa. 437 byte/event, serialisasi 0.000 s. Median per bagian (Rust): load 0.003 s, detect 0.001 s, broker 0.006 s, bootstrap 0.001 s.
- 1000000 M1: paritas percobaan LULUS (beda float terbesar 0.0e+00; 2614 event, 2347 sweep detektor). Python/Rust 3.67x. Pencatatan event: median +4.0%, RSS +3.0% dibanding tanpa. 417 byte/event, serialisasi 0.004 s. Median per bagian (Rust): load 0.024 s, detect 0.005 s, broker 0.063 s, bootstrap 0.004 s.

