# Quant Lab (Q1–Q5)

Satu jalur untuk menguji **tambahan nilai satu aturan**: sweep H1 searah H4, dimasuki langsung (kontrol C) atau
menunggu close M15 melewati pivot (perlakuan B). Hasil yang sah termasuk "belum cukup bukti".
Sumber: [brief.md](brief.md) · keputusan: [keputusan.md](keputusan.md) · rencana: [plan.md](plan.md) ·
angka: [benchmark.md](benchmark.md).
Q6–Q10 (diagnosis, ketahanan, portofolio, antrean, asisten): [q6-q10.md](q6-q10.md).

## Pakai

1. Impor M1 di **Data**, pilih dataset, klik **Lab**.
2. Isi draf, **Simpan & periksa spesifikasi**: diff C/B, biaya, jumlah percobaan, diagram fold, batas holdout.
3. **Bekukan**. Ini menulis partisi dev dan **menyegel holdout simbol itu di seluruh aplikasi**.
4. **Jalankan** (bisa dibatalkan). Status: Draf → Beku → Berjalan → Ditinjau / Gagal.
5. Baca Δ bp/hari, CI, p Holm, stres biaya, funnel. Klik satu peluang untuk melihat M15 dan level pada waktu
   keputusan, atau **Putar di chart**.
6. Ekspor `manifest.json`, `events.csv`, `daily.csv`. **Jejak audit** menampilkan semua percobaan.

> Segel Lab **tidak bisa dilepas dari aplikasi** (MVP tidak punya aksi final). Data simbol itu setelah batas tidak
> tampil lagi di chart, backtest, atau replay.

## Aturan yang dibekukan

| Bagian | Isi |
|---|---|
| Konteks H4 | Long bila high dan low H4 terakhir (tutup saat H1 selesai) lebih tinggi dari sebelumnya; short bila keduanya lebih rendah; selain itu netral |
| Peluang | Low H1 di bawah minimum 20 H1 sebelumnya lalu tutup di atasnya (short simetris); dua sisi diabaikan |
| Pivot | Pivot M15 terakhir (lebih ketat dari 2 bar tiap sisi, kedua bar kanan tutup sebelum jam sweep) dalam 40 bar |
| Kunci | Tidak ada setup baru selama 24 bar M15 setelah satu peluang diterima |
| C | Masuk open M1 pertama setelah H1 tutup |
| B | Close melewati pivot pada bar 1–8; batal bila close melewati wick lebih dulu |
| Keluar | Stop 1 tick di luar wick, target 1R dari fill, paling lambat akhir bar ke-24 |

`wait_bars`, `hold_bars`, dan parameter lain bisa diubah di draf. Varian dari "Duplikasi" harus mengubah tepat satu hal.

## Statistik

- `d_t = 10.000 × (Δequity B − Δequity C) / modal awal` per hari perdagangan NY 17:00, hari datar ikut.
- Hari tidak berpasangan → percobaan gagal, tidak diisi nol.
- Stationary bootstrap (Politis–Romano) pada pasangan hari, dalam fold, tidak menyambung lintas gap. Seed 1729,
  10.000 replikasi, L = 5 (sensitivitas 2 dan 10).
- p satu sisi untuk `H0: mean(d) ≤ δ`, dikoreksi Holm atas semua varian yang pernah dijalankan pada simbol itu.
- Gerbang: fill ≥ 30 per lengan per fold, hari ≥ 20 × L per fold, batas bawah CI > δ, p Holm ≤ 0,05, efek positif
  pada biaya 1,5×, drawdown dalam anggaran. Lolos semua = "lanjut ke tinjauan manusia", bukan bukti edge.

## Kalibrasi (simulasi null sintetis)

1.000 simulasi per baris, B = 2.000, L = 5, Holm atas 3 perbandingan independen (`bench_lab.py coverage`).
Kurung siku = interval Monte Carlo 95%.

| AR(1) phi | hari per fold x 5 | cakupan CI 95% (MC 95%) | galat keluarga Holm m=3 (MC 95%) | daya, mean 2 bp |
|---|---|---|---|---|
| 0.0 | 100 | 0.938 [0.921, 0.951] | 0.066 [0.052, 0.083] | 0.997 |
| 0.0 | 250 | 0.951 [0.936, 0.963] | 0.053 [0.041, 0.069] | 1.000 |
| 0.2 | 100 | 0.918 [0.899, 0.933] | 0.083 [0.067, 0.102] | 0.984 |
| 0.2 | 250 | 0.935 [0.918, 0.949] | 0.056 [0.043, 0.072] | 1.000 |
| 0.5 | 100 | 0.889 [0.868, 0.907] | 0.132 [0.112, 0.154] | 0.881 |
| 0.5 | 250 | 0.914 [0.895, 0.930] | 0.098 [0.081, 0.118] | 0.995 |

Tanpa autokorelasi metode terkalibrasi. **Dengan autokorelasi positif metode terlalu optimistis** (cakupan turun,
galat keluarga di atas 0,05), terutama pada fold pendek. Keputusan: metode diterima untuk tinjauan manusia, bukan
untuk klaim; hasil menampilkan peringatan bila autokorelasi lag-1 > 0,2.

## Integritas

- **Partisi dev**: berkas Parquet terpisah berisi baris sebelum batas, `0444`, di `DATA_DIR/lab/partitions/`.
  Proses anak hanya menerima jalur dan hash-nya.
- **Blokir**: hash dataset/partisi, kode mesin+Lab, atau dependensi berubah → percobaan gagal (terlihat di ledger).
- **Ledger**: percobaan hanya ditambah; retry dan batal terlihat; satu `idempotency_key` = satu percobaan.
- **Segel dicek ulang** saat menyimpan hasil, membaca event, dan ekspor. Ejaan simbol lain (`XAU_USD`, `XAUUSD.m`,
  `GOLD`) dianggap pasar yang sama.

## API

`GET/POST /api/lab/protocols`, `PUT /{id}`, `POST /{id}/duplicate|freeze`, `GET /{id}/preview|audit`,
`POST /{id}/attempts {idempotency_key}`, `GET /api/lab/attempts/{id}`, `/events?as_of_ms&fold&arm&reason`,
`/manifest.json`, `/events.csv`, `/daily.csv`. Job latar: `POST /api/jobs {kind: "lab", ...}`.
`DICKMOVE_LAB=0` mematikan seluruh route Lab.

## Kode

| Berkas | Isi |
|---|---|
| `server/app/lab/detector.py` | Detektor (acuan Python) |
| `rust/dickmove-core/src/lab.rs` | Detektor dan bootstrap Rust |
| `server/app/lab/runner.py` | Proses anak: fold, kedua lengan lewat broker yang ada, deret harian, event |
| `server/app/lab/stats.py` | Pasangan harian, bootstrap, Holm, gerbang |
| `server/app/lab/service.py`, `ledger.py`, `data.py` | Protokol, percobaan, partisi, segel |
| `web/src/LabPanel.tsx`, `LabCharts.tsx` | Dashboard |

## Cek

```sh
.venv/bin/maturin develop --release -m rust/dickmove-py/Cargo.toml
.venv/bin/pytest -q server                      # DICKMOVE_RUST_ENGINE=0 untuk jalur Python
cargo test --workspace
cd web && npm run typecheck && npm test && npx vite build && npx playwright test
cd server && ../.venv/bin/python bench_lab.py bench     # dan: coverage
```

## Batasan

- Belum ada evaluasi final berpasangan atau order live.
- Holdout dijaga di aplikasi dan proses anak, bukan terhadap orang atau skrip yang membaca berkas di `DATA_DIR`.
- Segel dicocokkan lewat nama simbol; dataset yang sama dengan nama tak berkerabat (mis. `TEST1`) tidak dikenali.
- Run yang dibuat **sebelum** freeze tetap tersimpan; Lab menandai holdout itu "sudah pernah terlihat".
  Endpoint lama `validate`, Portfolio X-Ray, dan ekspor walk-forward tidak memeriksa segel (sudah begitu sebelum Lab).
- Holm atas eksplorasi adaptif tidak memperbaiki pemilihan; data baru tetap diperlukan.
- Gap tak terjadwal = jeda > 75 menit selain akhir pekan; hari libur ikut memutus segmen.
- Screenshot di `bukti/` memakai data sintetis.
