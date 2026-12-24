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
- `population`: hari total, dipakai, dikecualikan, rerata seluruh hari dan hari dipakai, penanda fallback. Tampil di
  Q7, Q8, Q10, manifest, dan UI. Lintasan, drawdown, dan rezim memakai semua hari.
- CI dan p: t batch means yang di-studentisasi (`batch-t-v2`: batch ≥ 20 hari **per domain**, tidak melintasi gap atau
  fold; sensitivitas 10 dan 40). Hari di domain yang lebih pendek dari batch tidak masuk estimasi, CI, atau gerbang stres
  (`excluded_days`). **Deskriptif**: belum lolos kalibrasi null ([kalibrasi.md](kalibrasi.md)). Domain degenerat: tanpa
  CI, `insufficient`.
- Stationary bootstrap (Politis–Romano) tetap dipakai untuk lintasan drawdown di Q7.
- p satu sisi untuk `H0: mean(d) ≤ δ`, dikoreksi Holm atas semua varian yang pernah dijalankan pada simbol itu. Satu
  komputasi = satu pengujian (alias tidak menambah). Percobaan yang periodenya tersegel tetap dihitung, sebagai p = 1,
  tanpa dibaca. Koreksi dihitung ulang tiap kali dibaca, juga untuk studi Q7 yang sudah tersimpan.
- Gerbang: fill ≥ 30 per lengan per fold, hari ≥ 20 × L per fold, batas bawah CI > δ, p Holm ≤ 0,05, efek positif
  pada biaya 1,5×, drawdown dalam anggaran. Lolos semua = `descriptive`; "tinjauan manusia" (`review`) dimatikan
  sampai kalibrasi lolos.

## Kalibrasi

Lihat [kalibrasi.md](kalibrasi.md). Metode persentil versi Q1–Q10 gagal (FWER sampai 19%) dan sudah diganti.
Hasil lama yang dihitung dengan metode itu kini terbaca `insufficient`.

## Integritas

- **Partisi dev**: berkas Parquet terpisah berisi baris sebelum batas, `0444`, di `DATA_DIR/lab/partitions/`.
  Proses anak hanya menerima jalur dan hash-nya.
- **Blokir**: hash dataset/partisi, kode mesin+Lab, atau dependensi berubah → percobaan gagal (terlihat di ledger).
- **Ledger**: percobaan hanya ditambah; retry dan batal terlihat; satu `idempotency_key` = satu percobaan.
- **Satu gerbang segel** (`server/app/sealing.py`) untuk semua jalur baca: run, ekspor, validasi, X-Ray, CSV WF,
  daftar (disensor), eksperimen, hasil job, studi. Dicek lagi sesudah hitungan, sebelum menjawab atau menyimpan.
- **Kunci segel**: di Lab, freeze dan study seleksi antre pada kunci yang sama dengan jawaban yang membawa angka (draf,
  simpan, katalog bukti, percobaan, event, CSV, manifest, studi). Antrean FIFO; lewat 60 detik menjadi 503.
- **Migrasi mesin**: tombol "Migrasi mesin" membekukan ulang protokol yang sama persis pada mesin sekarang (bukan
  varian). Induk, segel, dan hasil lama tetap. Versi baru dihitung sebagai pembanding Holm baru.
- **Akhir rentang run** = bar data terakhir yang dipakai (`last` + panjang bar), bukan `end` (open candle terakhir).
  Arsip tanpa `last` dibatasi akhir candle-nya; bila tidak bisa dipastikan, rentangnya dianggap terbuka.
- **Paper**: attempt yang segmennya menyentuh segel disensor di daftar; detail, daily, events, reconciliation, evidence,
  perintah, dan impor segmen (termasuk unggah ulang) dijawab 403. Cek segel dan commit berjalan di bawah kunci segel.
- **Riwayat sebelum `start`** (pemanasan indikator, `ctx.tf`) dimulai sesudah periode tersegel terakhir di belakang
  rentang. Run lama yang melihat ke sana, dan diagnosis/entry-exit/temuan atas run yang datanya mencakupnya, ditolak.
- **Data dasar kasar**: POST dan replay memakai batas yang sama dengan GET run tersimpan (open bar + panjang bar), jadi jendela
  study seleksi bisa kehilangan bar terakhir sebelum periode final.
- **Development tersegel**: ranking, kandidat final, angka final run, run final itu, dan job atasnya disembunyikan.
- **Segel dicek ulang** saat menyimpan hasil, membaca event, dan ekspor. Ejaan simbol lain (`XAU_USD`, `XAUUSD.m`,
  `GOLD`) dianggap pasar yang sama.

## API

`GET/POST /api/lab/protocols`, `PUT /{id}`, `POST /{id}/duplicate|freeze`, `GET /{id}/preview|audit`,
`POST /{id}/attempts {idempotency_key}`, `GET /api/lab/attempts/{id}`, `/events?as_of_ms&fold&arm&reason`,
`/manifest.json`, `/events.csv`, `/daily.csv`. Job latar: `POST /api/jobs {kind: "lab", ...}`.
`DICKMOVE_LAB=0` mematikan seluruh route Lab.

Rencana antrean: `complete` = semua item punya hasil; `promotable` = lengkap **dan** semua verdict `review` (mustahil
selama belum terkalibrasi). Bukti, studi, dan verdict membawa `inference: "descriptive"`.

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
cd web && npx playwright test -c playwright.diag.config.ts
cd server && ../.venv/bin/python bench_lab.py bench     # kalibrasi: calibrate_inference_v2.py SEED
```

## Batasan

- Belum ada evaluasi final berpasangan atau order live.
- Holdout dijaga di aplikasi dan proses anak, bukan terhadap orang atau skrip yang membaca berkas di `DATA_DIR`.
- Segel dicocokkan lewat nama simbol; dataset yang sama dengan nama tak berkerabat (mis. `TEST1`) tidak dikenali.
- Run yang dibuat **sebelum** freeze tetap tersimpan; Lab menandai holdout itu "sudah pernah terlihat".
- Mesin backtest tunggal masih menganggap simbol tak dikenal tanpa `fx_rate` berkuotasi mata uang akun; hanya
  portofolio yang menolaknya. Helper umum `quote_to_account_rate` (`server/app/instruments.py`, cabang
  `pair is None`) mengembalikan 1; jaminan Q10 tidak berlaku untuk modul lain yang memakainya.
- Percobaan yang tersegel dihitung p = 1: koreksi Holm varian lain bisa lebih keras daripada yang sebenarnya.
- Kalibrasi `batch-t-v2` (metode produksi) gagal ([kalibrasi.md](kalibrasi.md)); seluruh CI dan p hanya deskriptif.
  `prewhite-hac-v3` lolos skenario wajib tetapi tidak dipakai: FWER-nya ±9% pada AR(2).
- Data dengan gap rapat (domain < 20 hari) hampir selalu tanpa CI, dan hari pendek yang dibuang mengubah estimand.
- Protokol anak yang sudah disimpan pengguna dari sebuah draf tetap ada dan memuat perubahannya (diterima, lihat
  [keputusan.md](keputusan.md)).
- Route di luar Lab tidak memegang kunci: body-nya diperiksa sesudah selesai, dan ditolak 409 bila ada segel baru
  (segel pasar mana pun). Permintaan tulis yang ditolak mungkin sudah tersimpan (`stored_id` disebut bila ada).
- Antrean FIFO hanya berlaku dalam satu `Store` (satu proses server). Antarproses, antrean SQLite tidak FIFO.
- Teks error di luar Lab (job backtest/sweep, eksperimen gagal) tidak disensor sesudah segel yang sudah ada.
- Salinan parameter terpilih tidak dikenali: eksperimen atas run final membuat run varian yang tetap terbuka, begitu
  pula backtest manual dengan parameter yang sama.
- Byte jawaban yang sedang terkirim saat freeze tidak bisa ditarik lagi.
- Draf dan bukti p buatan kode lama tidak mencatat keluarga koreksinya: p-nya tidak diulang lagi.
- Di keluarga campuran (satu anggota tersegel), katalog, draf baru, dan simpan ditolak untuk seluruh keluarga; riwayat
  draf bersumber terbuka tetap terbaca.
- Gerbang menilai rentang yang tercatat pada run/job, bukan isi berkas yang sudah diekspor sebelum freeze.
- Holm atas eksplorasi adaptif tidak memperbaiki pemilihan; data baru tetap diperlukan.
- Gap tak terjadwal = jeda > 75 menit selain akhir pekan; hari libur ikut memutus segmen.
- Screenshot di `bukti/` memakai data sintetis.
