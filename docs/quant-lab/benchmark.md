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

## Q6, Q7, Q10: kernel Python vs Rust release

`python bench_research.py bench` di `server/`, data sintetis. Kernel diukur dalam satu proses hangat, tanpa baca
berkas dan tanpa start proses anak; peak RSS tidak diukur. Paritas: ID, waktu, alasan, dan hitungan eksak; uang dan
statistik dalam 1e-8 (LULUS, beda terbesar 0).

CPU arm (12 core), macOS-27.3-arm64-arm-64bit, Python 3.9.6, numpy 2.0.2, 3 warmup + 20 ukur

| Kernel | Ukuran | Jalur | median s | p95 s |
|---|---|---|---|---|
| Q6 IC blok, B=2000 | 2000 baris, 250 hari | python | 0.5050 | 0.5122 |
| Q6 IC blok, B=2000 | 2000 baris, 250 hari | rust | 0.0136 | 0.0149 |
| Q6 IC blok, B=2000 | 2000 baris, 250 hari | Python/Rust | 37.2x | beda terbesar 0.0e+00 |
| Q6 IC blok, B=2000 | 20000 baris, 750 hari | python | 3.4251 | 3.6180 |
| Q6 IC blok, B=2000 | 20000 baris, 750 hari | rust | 0.1010 | 0.1074 |
| Q6 IC blok, B=2000 | 20000 baris, 750 hari | Python/Rust | 33.9x | beda terbesar 0.0e+00 |
| Q7 jalur Monte Carlo, R=10000 | 250 hari x 3 kolom | python | 0.1033 | 0.1060 |
| Q7 jalur Monte Carlo, R=10000 | 250 hari x 3 kolom | rust | 0.0029 | 0.0031 |
| Q7 jalur Monte Carlo, R=10000 | 250 hari x 3 kolom | Python/Rust | 35.1x | beda terbesar 0.0e+00 |
| Q7 jalur Monte Carlo, R=10000 | 1000 hari x 3 kolom | python | 0.4436 | 0.4480 |
| Q7 jalur Monte Carlo, R=10000 | 1000 hari x 3 kolom | rust | 0.0106 | 0.0109 |
| Q7 jalur Monte Carlo, R=10000 | 1000 hari x 3 kolom | Python/Rust | 41.8x | beda terbesar 0.0e+00 |
| Q10 rekening bersama | 1 simbol x 100000 M1 | python | 0.0111 | 0.0112 |
| Q10 rekening bersama | 1 simbol x 100000 M1 | rust | 0.0071 | 0.0076 |
| Q10 rekening bersama | 1 simbol x 100000 M1 | Python/Rust | 1.6x | beda terbesar 0.0e+00 |
| Q10 rekening bersama | 2 simbol x 100000 M1 | python | 0.0208 | 0.0213 |
| Q10 rekening bersama | 2 simbol x 100000 M1 | rust | 0.0095 | 0.0097 |
| Q10 rekening bersama | 2 simbol x 100000 M1 | Python/Rust | 2.2x | beda terbesar 0.0e+00 |
| Q10 rekening bersama | 10 simbol x 100000 M1 | python | 0.1330 | 0.1402 |
| Q10 rekening bersama | 10 simbol x 100000 M1 | rust | 0.0293 | 0.0310 |
| Q10 rekening bersama | 10 simbol x 100000 M1 | Python/Rust | 4.5x | beda terbesar 0.0e+00 |
| Q10 rekening bersama | 1 simbol x 1000000 M1 | python | 0.1226 | 0.1254 |
| Q10 rekening bersama | 1 simbol x 1000000 M1 | rust | 0.0732 | 0.0806 |
| Q10 rekening bersama | 1 simbol x 1000000 M1 | Python/Rust | 1.7x | beda terbesar 0.0e+00 |
| Q10 rekening bersama | 2 simbol x 1000000 M1 | python | 0.2263 | 0.2458 |
| Q10 rekening bersama | 2 simbol x 1000000 M1 | rust | 0.0980 | 0.0999 |
| Q10 rekening bersama | 2 simbol x 1000000 M1 | Python/Rust | 2.3x | beda terbesar 0.0e+00 |
| Q10 rekening bersama | 10 simbol x 1000000 M1 | python | 1.3848 | 1.4069 |
| Q10 rekening bersama | 10 simbol x 1000000 M1 | rust | 0.2951 | 0.3145 |
| Q10 rekening bersama | 10 simbol x 1000000 M1 | Python/Rust | 4.7x | beda terbesar 0.0e+00 |

Rekening bersama hanya menghitung simulator (intent sudah jadi). Keuntungan Rust di situ kecil (1,6x–4,7x) karena
acuan Python sudah melompati menit saat tidak ada posisi.

## Kalibrasi uji Q7 (null sintetis dengan volatilitas berkelompok)

`python bench_research.py coverage`: 1.000 simulasi per baris, B = 2.000, L = 5, Holm atas 3 perbandingan
independen. Kurung siku = interval Monte Carlo 95%.

| AR(1) phi, GARCH(0.10, 0.85) | hari per fold x 5 | cakupan CI 95% (MC 95%) | galat keluarga Holm m=3 (MC 95%) | daya, mean 2 bp |
|---|---|---|---|---|
| 0.0 | 100 | 0.929 [0.911, 0.943] | 0.072 [0.058, 0.090] | 0.995 |
| 0.0 | 250 | 0.944 [0.928, 0.957] | 0.043 [0.032, 0.057] | 1.000 |
| 0.2 | 100 | 0.925 [0.907, 0.940] | 0.079 [0.064, 0.097] | 0.978 |
| 0.2 | 250 | 0.940 [0.924, 0.953] | 0.039 [0.029, 0.053] | 1.000 |
| 0.5 | 100 | 0.879 [0.857, 0.898] | 0.136 [0.116, 0.159] | 0.894 |
| 0.5 | 250 | 0.903 [0.883, 0.920] | 0.107 [0.089, 0.128] | 0.996 |

Pada AR 0,5 metode terlalu optimistis (cakupan 0,88–0,90; galat keluarga 0,11–0,14). Sama dengan batasan Q3.
