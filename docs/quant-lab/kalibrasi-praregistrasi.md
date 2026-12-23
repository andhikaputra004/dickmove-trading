# Kalibrasi inferensi: praregistrasi (ditulis sebelum simulasi dijalankan)

Temuan audit D dan E. Berkas ini di-commit sebelum hasil ada; hasil ditulis terpisah di [kalibrasi.md](kalibrasi.md).

## Hipotesis nol dan bentuk keluarga

Selisih harian BOS − kontrol bermean 0, delta = 0, uji satu sisi 5%, CI dua sisi 95%.
Satu keluarga = 5 hipotesis independen, koreksi Holm. 5000 keluarga per skenario.

## Skenario wajib (menentukan lolos/gagal)

Semua 5 fold × 100 hari (bentuk audit), inovasi Gaussian, awal tiap fold dari distribusi stasioner.

| Nama | Isi |
|---|---|
| iid | φ = 0 |
| ar | AR(1) φ = 0,5 |
| hetero | GARCH(1,1) ω = 0,05, α = 0,10, β = 0,85 |
| gap | AR(1) φ = 0,3 dengan 4 pemutus domain acak per fold (potongan minimal 1 hari) |
| short | AR(1) φ = 0,5 pada 1 fold × 100 hari (domain terkecil yang boleh berstatus review) |

## Toleransi

Untuk tiap skenario wajib, dengan SE Monte Carlo dari variasi antar keluarga:

- FWER: estimasi + 1,96 SE ≤ 6,0% (target 5%, toleransi +1 poin).
- Cakupan CI: estimasi − 1,96 SE ≥ 93,5% (target 95%, toleransi −1,5 poin).

Cakupan di atas target (konservatif) tidak menggagalkan.
Kasus yang ditahan gerbang degenerasi dihitung tidak menolak (p = 1); untuk cakupan dikeluarkan dan proporsinya dilaporkan.

## Kandidat, urut; yang dipilih ialah yang pertama lolos semua skenario

1. `percentile`: stationary bootstrap, CI persentil, L = 5 (produksi saat ini, pembanding).
2. `student-5`, `student-10`, `student-20`: block bootstrap yang di-studentisasi, panjang blok tetap L.
3. `batch-t-20`, `batch-t-25`: t batch means. Tiap domain dipotong jadi floor(n/L) batch berurutan hampir sama
   panjang (minimal L); df = jumlah batch − 1.

Panjang blok tidak ditala dari data.

## Konfirmasi

Seleksi memakai seed 192. Kandidat terpilih diulang sekali dengan seed 20261223 (5000 keluarga baru).
Konfirmasi gagal pada satu skenario = kandidat gugur, status turun ke deskriptif (verdict tidak pernah `review`).

## Diagnosis tambahan (tidak menentukan)

AR φ = 0,8; selisih jarang (90% hari nol, sisanya berekor berat t(3)).
