# Quant Lab (Q1–Q5)

Satu jalur untuk menguji **tambahan nilai satu aturan**: sweep H1 searah H4, dimasuki langsung (kontrol C) atau
menunggu close M15 melewati pivot (perlakuan B). Hasil yang sah termasuk "belum cukup bukti".
Sumber: [brief.md](brief.md) · keputusan: [keputusan.md](keputusan.md) · rencana: [plan.md](plan.md) ·
angka: [benchmark.md](benchmark.md).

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

- Belum ada evaluasi final berpasangan, AI, Q6+, atau order live.
- Holdout dijaga di aplikasi dan proses anak, bukan terhadap orang atau skrip yang membaca berkas di `DATA_DIR`.
- Segel dicocokkan lewat nama simbol; dataset yang sama dengan nama tak berkerabat (mis. `TEST1`) tidak dikenali.
- Run yang dibuat **sebelum** freeze tetap tersimpan; Lab menandai holdout itu "sudah pernah terlihat".
  Endpoint lama `validate`, Portfolio X-Ray, dan ekspor walk-forward tidak memeriksa segel (sudah begitu sebelum Lab).
- Holm atas eksplorasi adaptif tidak memperbaiki pemilihan; data baru tetap diperlukan.
- Gap tak terjadwal = jeda > 75 menit selain akhir pekan; hari libur ikut memutus segmen.
- Screenshot di `bukti/` memakai data sintetis.
