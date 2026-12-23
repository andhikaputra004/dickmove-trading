# Laporan akhir Quant Lab Q1–Q5

**Status:** selesai di branch `Andhika/quant-lab-q1-q5`. **PR belum dibuat: `gh` belum login.**
Buka: <https://github.com/andhikaputra004/dickmove-trading/pull/new/Andhika/quant-lab-q1-q5> (teks: `pr.md`).
CI: repo tidak punya workflow; semua angka di bawah dari run lokal.

## Hasil per Q
| Q | Hasil |
|---|---|
| Q1 | Protokol beku, ledger percobaan, partisi dev read-only, segel holdout |
| Q2 | Builder hipotesis; kontrol vs BOS lewat broker yang ada; detektor Python + Rust |
| Q3 | Deret harian berpasangan, biaya/stres, stationary bootstrap, Holm, gerbang |
| Q4 | Tab Lab: funnel, bukti, replay, ekspor, audit (screenshot di `bukti/`) |
| Q5 | Benchmark, simulasi cakupan, regresi |

## Benchmark (median detik, 20 ukur; paritas LULUS, beda float 0)
| Data | Ukuran | Python | Rust release |
|---|---|---|---|
| 100 ribu M1 | proses percobaan utuh | 0,308 | 0,230 (1,3x) |
| 1 juta M1 | proses percobaan utuh | 0,667 | 0,332 (2,0x) |
| 1 juta M1 | hitung saja | 0,382 | 0,103 (3,7x) |
| 1 juta M1 | detektor | 0,0182 | 0,0021 |
| 788 hari | bootstrap B=10.000 | 0,052 | 0,0029 |
| 1 juta M1 | peak RSS | 1946 MB | 153 MB |

## Tes
pytest 692 (Rust) dan 646 + 24 skip (tanpa Rust), cargo 26, vitest 137, Playwright lab/decisions/diagnosis lulus.
`app.spec.ts:458` gagal tidak menentu, juga di base (4 dari 4).

## Keputusan utama
Lihat `keputusan.md` (D1–D15). Terpenting: holdout = 20% ujung data; Holm dihitung atas semua varian per simbol;
segel Lab dan K6 tidak ditumpuk pada satu simbol; Decision Log dipakai sebagai base lalu `main` di-merge.

## Batasan
- **Freeze menyegel ujung data simbol di seluruh aplikasi dan tidak bisa dilepas dari UI.**
- Autokorelasi positif membuat CI terlalu sempit (AR 0,5: cakupan 0,89; galat keluarga 0,13 pada 100 hari/fold).
- Belum ada evaluasi final berpasangan, AI, atau Q6+. Holdout asli tidak pernah dibuka; semua uji sintetis.
- Endpoint lama `validate`, X-Ray, dan ekspor walk-forward tidak memeriksa segel (sudah begitu sebelumnya).
- Review agent segar mencakup W1–W4; merge `main` dan perbaikan review kedua hanya diverifikasi tes.
