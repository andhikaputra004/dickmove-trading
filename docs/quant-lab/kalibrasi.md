# Kalibrasi inferensi: hasil

Protokol: [kalibrasi-praregistrasi.md](kalibrasi-praregistrasi.md), di-commit (`7e5a429`) sebelum simulasi.
Ulangi: `cd server && ../.venv/bin/python calibrate_inference.py select --all` dan `confirm batch-t-20 --all`.
5000 keluarga × 5 hipotesis per baris. Galat marginal = proporsi p ≤ 0,05 (target 5%).

## Kesimpulan

**Tidak ada kandidat yang lolos semua skenario wajib.** Sesuai praregistrasi, `stats.CALIBRATED = False`:
verdict tidak pernah `review`. Hasil yang memenuhi semua gerbang berstatus `descriptive`.

CI dan p yang ditampilkan memakai `batch-t-20`, kandidat paling dekat dengan target. Galatnya jauh lebih kecil dari
metode lama (FWER 4,4–6,1% lawan 6,5–19,2%), tetapi tetap deskriptif.

## Seleksi (seed 192)

| kandidat | skenario | galat marginal | cakupan CI ± 1,96 SE | FWER ± 1,96 SE | ditahan | hasil |
|---|---|---|---|---|---|---|
| percentile | iid | 5.81% | 93.42% ± 0.31 | 6.82% ± 0.70 | 0.00% | GAGAL |
| percentile | ar | 8.98% | 88.59% ± 0.40 | 14.22% ± 0.97 | 0.00% | GAGAL |
| percentile | hetero | 5.92% | 93.60% ± 0.30 | 6.52% ± 0.68 | 0.00% | GAGAL |
| percentile | gap | 11.04% | 85.32% ± 0.44 | 19.22% ± 1.09 | 0.00% | GAGAL |
| percentile | short | 9.68% | 87.20% ± 0.42 | 16.66% ± 1.03 | 0.00% | GAGAL |
| student-5 | iid | 5.10% | 94.52% ± 0.29 | 5.80% ± 0.65 | 0.00% | GAGAL |
| student-5 | ar | 7.83% | 90.27% ± 0.38 | 11.08% ± 0.87 | 0.00% | GAGAL |
| student-5 | hetero | 5.50% | 94.50% ± 0.28 | 5.82% ± 0.65 | 0.00% | GAGAL |
| student-5 | gap | 7.12% | 91.70% ± 0.34 | 9.36% ± 0.81 | 0.00% | GAGAL |
| student-5 | short | 7.79% | 90.75% ± 0.37 | 10.00% ± 0.83 | 0.00% | GAGAL |
| student-10 | iid | 5.43% | 94.02% ± 0.30 | 5.94% ± 0.66 | 0.00% | GAGAL |
| student-10 | ar | 6.62% | 92.44% ± 0.33 | 8.16% ± 0.76 | 0.00% | GAGAL |
| student-10 | hetero | 5.68% | 93.87% ± 0.29 | 6.62% ± 0.69 | 0.00% | GAGAL |
| student-10 | gap | 8.01% | 90.54% ± 0.36 | 11.64% ± 0.89 | 0.00% | GAGAL |
| student-10 | short | 6.41% | 92.52% ± 0.33 | 7.48% ± 0.73 | 0.00% | GAGAL |
| student-20 | iid | 6.12% | 93.07% ± 0.31 | 7.22% ± 0.72 | 0.00% | GAGAL |
| student-20 | ar | 6.60% | 92.58% ± 0.33 | 7.78% ± 0.74 | 0.00% | GAGAL |
| student-20 | hetero | 6.41% | 92.59% ± 0.32 | 7.96% ± 0.75 | 0.00% | GAGAL |
| student-20 | gap | 12.67% | 82.46% ± 0.47 | 23.66% ± 1.18 | 0.00% | GAGAL |
| student-20 | short | 6.85% | 92.50% ± 0.33 | 7.50% ± 0.73 | 0.00% | GAGAL |
| batch-t-20 | iid | 5.00% | 94.90% ± 0.27 | 5.00% ± 0.60 | 0.00% | lolos |
| batch-t-20 | ar | 5.70% | 94.13% ± 0.29 | 6.10% ± 0.66 | 0.16% | GAGAL |
| batch-t-20 | hetero | 5.04% | 95.32% ± 0.26 | 4.42% ± 0.57 | 0.00% | lolos |
| batch-t-20 | gap | 5.27% | 94.69% ± 0.28 | 5.82% ± 0.65 | 0.00% | GAGAL |
| batch-t-20 | short | 5.27% | 94.44% ± 0.30 | 5.06% ± 0.61 | 6.10% | lolos |
| batch-t-25 | iid | 4.97% | 94.78% ± 0.28 | 5.04% ± 0.61 | 0.00% | lolos |
| batch-t-25 | ar | 5.58% | 94.31% ± 0.29 | 6.08% ± 0.66 | 0.16% | GAGAL |
| batch-t-25 | hetero | 4.96% | 95.26% ± 0.26 | 4.70% ± 0.59 | 0.00% | lolos |
| batch-t-25 | gap | 5.20% | 94.78% ± 0.27 | 5.52% ± 0.63 | 0.00% | GAGAL |
| batch-t-25 | short | 5.17% | 94.40% ± 0.30 | 5.40% ± 0.63 | 6.10% | GAGAL |

## Seed konfirmasi (20261223) untuk `batch-t-20`, plus diagnosis

Dijalankan walaupun kandidat sudah gugur, supaya galat metode yang ditampilkan diketahui dari data baru.

| kandidat | skenario | galat marginal | cakupan CI ± 1,96 SE | FWER ± 1,96 SE | ditahan | hasil |
|---|---|---|---|---|---|---|
| batch-t-20 | iid | 4.96% | 94.97% ± 0.27 | 4.88% ± 0.60 | 0.00% | lolos |
| batch-t-20 | ar | 5.32% | 94.50% ± 0.28 | 5.64% ± 0.64 | 0.12% | GAGAL |
| batch-t-20 | hetero | 4.72% | 95.29% ± 0.26 | 4.22% ± 0.56 | 0.00% | lolos |
| batch-t-20 | gap | 5.07% | 94.90% ± 0.27 | 5.12% ± 0.61 | 0.00% | lolos |
| batch-t-20 | short | 5.34% | 94.14% ± 0.30 | 5.40% ± 0.63 | 5.96% | GAGAL |
| batch-t-20 | ar08 | 0.00% | – | 0.00% ± 0.00 | 100.00% | info |
| batch-t-20 | sparse | 4.58% | 95.71% ± 0.25 | 3.20% ± 0.49 | 0.00% | info |

## Ulangan sesudah audit kedua (23 Desember 2026)

Metode tidak diubah (perbaikan `t_tail` hanya menyentuh t sekitar nol dan sangat besar). `confirm batch-t-20 --all`
identik sebelum dan sesudah perbaikan terakhir; `select` (seed 192) mengulang angka tabel seleksi di atas.
Simulasi auditor (`nulls.py`, seed 192, 5000 keluarga × 5, gap = domain `[4,16] × 25`):

| skenario | galat marginal | cakupan tersedia | FWER ± 1,96 SE |
|---|---:|---:|---:|
| iid | 5,00% | 94,90% | 5,00% ± 0,60 |
| AR 0,5 | 5,49% | 94,25% | **6,24% ± 0,67** |
| heteroskedastik | 4,92% | 95,07% | 4,74% ± 0,59 |
| gap | 5,00% | 94,90% | 5,00% ± 0,60 |

Rentang AR 0,5 (5,57–6,91%) tetap di atas 5%. `stats.CALIBRATED` tetap `False`.

## Cara membaca

- Selisih yang menggagalkan `batch-t` kecil (FWER 5,4–6,1% dengan ketidakpastian ±0,6), tetapi toleransi tidak
  dilonggarkan setelah hasil terlihat.
- `short` menahan ±6% deret lewat gerbang autokorelasi; `ar08` ditahan seluruhnya.
- Gerbang tambahan `autokorelasi lag-1 > 0,6` dan syarat domain (lihat di bawah) tidak ada di praregistrasi. Keduanya
  hanya bisa menahan hasil (p = 1), jadi tidak bisa menaikkan galat.
- Simulasi Rust tidak dipakai: seluruh kalibrasi selesai dalam hitungan menit dengan numpy, dan yang diuji adalah
  fungsi produksi `stats.estimate`.
- Jalan menuju `review` lagi: praregistrasi baru (mis. batch lebih panjang), seed baru, lalu baru ubah
  `CALIBRATED`. Itu keputusan pemilik.

## Domain degenerat (temuan E)

Tanpa interval dan p = 1 bila salah satu: blok efektif per fold < 4 (fold < 80 hari); kurang dari 50% hari ada di
rentang tak terputus ≥ L; autokorelasi harian > 0,6; antar blok tidak bervariasi.

## v2: `batch-t-v2`, batch per domain (dipisah dari v1)

Protokol: [kalibrasi-praregistrasi-v2.md](kalibrasi-praregistrasi-v2.md), di-commit (`90d98ca`) sebelum simulasi.
Semua angka di atas adalah `batch-t-v1` (batch per fold) dan tidak diubah. Reproduksinya memakai commit `2e87d14`.

**Hasil: GAGAL di kedua tahap.** `stats.CALIBRATED` tetap `False`; tidak ada `review` atau promosi.

| seed | skenario | galat marginal | cakupan CI ± 1,96 SE | FWER ± 1,96 SE | ditahan | hasil |
|---|---|---|---|---|---|---|
| 31001 | iid | 5.02% | 94.96% ± 0.27 | 5.12% ± 0.61 | 0.00% | lolos |
| 31001 | ar | 5.52% | 94.15% ± 0.29 | 5.86% ± 0.65 | 0.15% | GAGAL |
| 31001 | hetero | 5.28% | 94.87% ± 0.28 | 4.78% ± 0.59 | 0.00% | lolos |
| 31001 | gap | 0.00% | - | 0.00% ± 0.00 | 100.00% | GAGAL |
| 31001 | short | 5.28% | 94.18% ± 0.30 | 4.90% ± 0.60 | 6.12% | lolos |
| 31001 | gaplong | 5.43% | 94.62% ± 0.28 | 5.88% ± 0.65 | 0.00% | info |
| 31001 | ar08 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31001 | sparse | 4.76% | 95.34% ± 0.26 | 3.82% ± 0.53 | 0.00% | info |
| 31002 | iid | 4.84% | 95.13% ± 0.27 | 4.84% ± 0.59 | 0.00% | lolos |
| 31002 | ar | 5.50% | 94.28% ± 0.29 | 5.14% ± 0.61 | 0.13% | lolos |
| 31002 | hetero | 4.82% | 95.18% ± 0.27 | 5.28% ± 0.62 | 0.00% | lolos |
| 31002 | gap | 0.00% | 100.00% ± 0.00 | 0.00% ± 0.00 | 100.00% | lolos |
| 31002 | short | 5.66% | 94.10% ± 0.30 | 5.54% ± 0.63 | 5.84% | GAGAL |
| 31002 | gaplong | 5.14% | 94.77% ± 0.28 | 5.38% ± 0.63 | 0.00% | info |
| 31002 | ar08 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31002 | sparse | 4.80% | 95.68% ± 0.25 | 3.72% ± 0.52 | 0.00% | info |

- Seleksi 31001 gagal di `ar` (FWER atas 6,51%) dan `gap`. Konfirmasi 31002 gagal di `short` (FWER atas 6,17%).
- `gap` praktis selalu ditahan (domain rerata 20 hari), sesuai dugaan. "lolos" pada seed 31002 hanya formal: cakupan
  dihitung dari segelintir kasus yang tidak ditahan. Metode ini **tidak punya inferensi** untuk data bergap rapat.
- Tanpa gap (`iid`, `ar`, `hetero`, `short`) hitungan v2 sama dengan v1; selisih dari tabel v1 adalah seed baru.
- `gaplong` (diagnosis): satu gap per fold, FWER 5,9% dan 5,4%.

## Unit angka di semua tabel (ditambahkan sesudah audit pra-merge; angka tidak diubah)

| Kolom | Unit |
|---|---|
| Cakupan CI | **Per keluarga**: tiap keluarga (5 hipotesis) memberi proporsi CI-nya yang memuat 0, lalu dirata-ratakan atas keluarga yang menghasilkan minimal satu CI. SE antar keluarga. Bukan rerata per CI |
| FWER | Per keluarga: ada minimal satu penolakan Holm |
| Galat marginal | Per hipotesis (dirata-ratakan per keluarga); yang ditahan dihitung tidak menolak |
| Ditahan | Per hipotesis |

Replikasi auditor menghitung cakupan **per CI**; bedanya kecil (mis. `short` seed 31002: 94,116% per CI, 94,10% per
keluarga) dan tidak mengubah putusan. Praregistrasi v1 dan v2 tidak diubah.

## v3: `prewhite-hac-v3` (dipisah dari v1 dan v2)

Protokol: [kalibrasi-praregistrasi-v3.md](kalibrasi-praregistrasi-v3.md), di-commit (`5e6e73a`) sebelum simulasi.
Angka v1 dan v2 di atas tidak diubah. v2 pada seed 31001 dan 31002 dijalankan ulang dan identik baris demi baris dengan
tabel auditor. Ulangi: `cd server && ../.venv/bin/python calibrate_inference_v3.py 31001` (lalu `31002`, `31003`).

**Hasil: LOLOS semua skenario wajib di 31001 dan 31002 (dan di pemeriksaan tambahan 31003).**
**Tidak diaktifkan:** produksi tetap `batch-t-v2`, `stats.CALIBRATED = False`. Rekomendasi: jangan aktifkan dulu.
Diagnosis `ar2` menunjukkan FWER 9,1–9,5% begitu ketergantungannya bukan AR(1), jadi kelulusan ini hanya berlaku untuk
keluarga skenario yang diuji. `ma5` seluruhnya ditahan gerbang autokorelasi (lag-1 0,83).

| seed | skenario | galat marginal | cakupan CI ± 1,96 SE | FWER ± 1,96 SE | ditahan | hasil |
|---|---|---|---|---|---|---|
| 31001 | iid | 5.09% | 95.05% ± 0.27 | 5.04% ± 0.61 | 0.00% | lolos |
| 31001 | ar | 4.83% | 95.25% ± 0.26 | 4.66% ± 0.58 | 0.15% | lolos |
| 31001 | hetero | 5.19% | 95.01% ± 0.27 | 4.56% ± 0.58 | 0.00% | lolos |
| 31001 | gap | 4.94% | 95.08% ± 0.27 | 4.70% ± 0.59 | 0.00% | lolos |
| 31001 | short | 4.38% | 95.71% ± 0.26 | 4.14% ± 0.55 | 6.12% | lolos |
| 31001 | gaplong | 5.06% | 95.15% ± 0.27 | 5.02% ± 0.61 | 0.00% | info |
| 31001 | ar08 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31001 | sparse | 4.77% | 95.41% ± 0.26 | 3.70% ± 0.52 | 0.00% | info |
| 31001 | ma5 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31001 | ar2 | 7.14% | 91.99% ± 0.34 | 9.24% ± 0.80 | 0.00% | info |
| 31001 | gapindep | 4.30% | 95.86% ± 0.25 | 3.78% ± 0.53 | 0.01% | info |
| 31002 | iid | 4.84% | 95.16% ± 0.27 | 4.48% ± 0.57 | 0.00% | lolos |
| 31002 | ar | 4.64% | 95.45% ± 0.26 | 3.86% ± 0.53 | 0.13% | lolos |
| 31002 | hetero | 4.74% | 95.25% ± 0.27 | 5.12% ± 0.61 | 0.00% | lolos |
| 31002 | gap | 4.88% | 95.02% ± 0.27 | 4.86% ± 0.60 | 0.00% | lolos |
| 31002 | short | 4.46% | 95.65% ± 0.26 | 3.62% ± 0.52 | 5.84% | lolos |
| 31002 | gaplong | 4.76% | 95.31% ± 0.26 | 4.74% ± 0.59 | 0.00% | info |
| 31002 | ar08 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31002 | sparse | 4.83% | 95.68% ± 0.25 | 3.42% ± 0.50 | 0.00% | info |
| 31002 | ma5 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31002 | ar2 | 7.04% | 92.06% ± 0.34 | 9.54% ± 0.81 | 0.00% | info |
| 31002 | gapindep | 4.08% | 96.12% ± 0.24 | 3.14% ± 0.48 | 0.02% | info |
| 31003 | iid | 5.08% | 94.90% ± 0.27 | 4.82% ± 0.59 | 0.00% | lolos |
| 31003 | ar | 4.78% | 95.45% ± 0.26 | 4.02% ± 0.54 | 0.12% | lolos |
| 31003 | hetero | 4.77% | 95.05% ± 0.27 | 4.44% ± 0.57 | 0.00% | lolos |
| 31003 | gap | 4.93% | 95.23% ± 0.26 | 4.30% ± 0.56 | 0.00% | lolos |
| 31003 | short | 4.30% | 95.59% ± 0.26 | 3.66% ± 0.52 | 6.00% | lolos |
| 31003 | gaplong | 5.20% | 95.16% ± 0.27 | 4.88% ± 0.60 | 0.00% | info |
| 31003 | ar08 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31003 | sparse | 4.87% | 95.56% ± 0.25 | 3.58% ± 0.51 | 0.00% | info |
| 31003 | ma5 | 0.00% | - | 0.00% ± 0.00 | 100.00% | info |
| 31003 | ar2 | 7.09% | 92.26% ± 0.33 | 9.14% ± 0.80 | 0.00% | info |
| 31003 | gapindep | 4.43% | 95.93% ± 0.24 | 4.12% ± 0.55 | 0.01% | info |

- Kriteria tidak diubah. SE MC FWER ±0,31%, jadi satu baris bisa gagal karena kebetulan bahkan untuk metode yang tepat;
  di sini tidak ada yang gagal.
- `short` agak konservatif (FWER 3,6–4,1%).
- Data seed 31001/31002 sudah dilihat saat mendiagnosis v2; 31003 belum.
- Rust tidak dipakai: satu seed v3 selesai dalam hitungan menit dengan numpy, jadi tidak ada paritas yang perlu dijaga.
- Keputusan untuk Andhika: memakai v3 di produksi berarti mengubah `stats.py`, yang membuat semua protokol beku perlu
  "Migrasi". Saran sebelum itu: praregistrasi lanjutan dengan ketergantungan di luar AR(1) sebagai skenario wajib.
