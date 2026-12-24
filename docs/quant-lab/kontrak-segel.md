# Kontrak segel (aktif)

Segel menutup sebuah periode **satu pasar** (simbol kanonik: `GOLD` = `XAUUSD`). Apa pun yang dihitung dari
data periode itu adalah hasilnya, kapan pun dan bagaimanapun dibuat. Sumber segel: study seleksi (`seals`,
dilepas sesudah evaluasi final) dan holdout Lab (`lab_seals`, permanen). Kodenya `server/app/sealing.py`.

## Satu pintu: `Gate`

| Keperluan | Panggilan |
|---|---|
| Rentang baru dari permintaan | `guard(symbol, start, gate.request_end(dataset, end), apa)` |
| Run tersimpan | `guard_run`; laporan yang membaca bar sebelum entry: `guard_look_back` |
| Daftar | `censor_run`, `censor_study`, `censor_experiment`, `censor_audit` |
| Run final study | `guard_choice` (pilihan adalah hasil data pengembangan) |

Cek saat **membaca**, sebelum menghitung atau menulis, dan cek ulang sebelum menyimpan.

Laporan impor dataset (`GET`/`POST /api/datasets`) tidak memuat bad tick dari periode tersegel atau dari sepuluh
bar di sekitarnya, dan menandai `anomalies_sealed`.

## Batas waktu

- `data_end`: menit terakhir yang dipakai hasil = `last` + panjang bar dasar − 1 (data H4 ke atas + 1 jam).
- `request_end`: sama, untuk permintaan baru, supaya `POST` dan `GET` sepakat.
- `history_from`: riwayat mulai sesudah segel terakhir yang berakhir sebelum `start`; run menyimpannya, dan
  turunannya (diagnosis, replay SL, entry/exit, temuan) memotong bar dengan nilai yang sama.
- Candle: dibandingkan `bars["end"]` (sadar DST), bukan waktu buka + durasi nominal.
- Indikator dengan `end` terbuka dipotong sebelum segel; `end` eksplisit yang menyentuh segel: 403.

## Kunci `seal_lock`

- Semua penulis segel (`Lab.freeze`, `Lab.migrate`, `POST /api/selection`) dan semua keputusan yang tidak boleh
  lebih tua dari segel (impor dan perintah Paper, jawaban berangka Lab) memegang `Store.seal_lock()`.
- Antarproses, tidak reentrant. Gagal mendapat kunci: 503. Penulis segel dan Paper tidak meninggalkan berkas atau
  baris baru; percobaan Lab yang sudah dihitung tetap tersimpan (yang gagal hanya jawabannya).
- Berkas sementara memakai `tempfile.mkstemp`.
- Middleware: jawaban yang tidak dibuat di bawah kunci dibuang (409) bila segel baru muncul. `carries_results`
  memeriksa semua baca, dan semua tulis kecuali `/api/preview`, `/api/datasets`, `/api/jobs`, `/api/drawings`,
  `/api/projects`, `/api/lab/`, `POST /api/selection`. Jawaban error tulis selalu diperiksa.

## Route baru

Tambahkan probe (atau `EXEMPT` beralasan) di `server/tests/test_seal_invariants.py`. Tanpa itu tes gagal.

## Kalibrasi dan promosi

Produksi `batch-t-v2`, `CALIBRATED = False`: hasil deskriptif, tidak bisa dipromosikan. `prewhite-hac-v3` tidak
aktif (gagal kalibrasi). Mengaktifkan butuh praregistrasi yang lulus dan entri `PREREGISTERED` di
`scripts/check_invariants.py`.

## Batas yang diketahui

Teks error job non-Lab tidak disensor bila segelnya sudah ada; unduhan sebelum segel tidak bisa ditarik; salinan
parameter terpilih (backtest baru yang sama) tetap terbuka.
