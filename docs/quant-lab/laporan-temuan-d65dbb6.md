# Laporan perbaikan temuan audit `d65dbb6`

Branch `Andhika/quant-lab-temuan-d65dbb6`, dari `origin/main` `d65dbb63b05662b463043b9fb14c4a591c7872d6`.
SHA kode terakhir: `af5a33334e09306333f397b0715f3014990ced38` (laporan ini di-commit sesudahnya). Acuan uji ulang:
audit independen `d65dbb6`. **Tanpa merge, rilis, atau promosi.** Semua data sintetis; holdout asli, broker, dan
order tidak disentuh. Produksi tetap `batch-t-v2`, `CALIBRATED = False`, v3 tidak aktif.

Tes: `server/tests/test_temuan_d65dbb6.py`, `web/tests/paperSealed.test.tsx`.

## Temuan

| # | Temuan | Status | Tes regresi | Sisa risiko |
|---|---|---|---|---|
| 1 | P0 Paper: enam GET tetap 200; import tersalip freeze tetap tersimpan | Diperbaiki | `test_a_lab_seal_censors…`, `…selection_seal_closes_paper_reads…`, `…comes_first_leaves…`, `…another_process…`, `…commit_that_comes_first…`, `…command_answers_no_status…`, Vitest `paperSealed` | Perintah (termasuk `stop`) ikut ditolak pada attempt tersegel. Segmen baru di luar segel masih diterima, hasilnya tetap tersembunyi |
| 2 | P0 candle DST (`H4`, `D1`, `W1`) | Diperbaiki | `test_no_candle_of_a_dst_week…` (H4/D1/W1/M1 × jam 17 dan 18), `…h4_candle_of_five_hours…` | – |
| 3 | P0 batas run memakai open candle terakhir (`run.last`) | Diperbaiki | `…weekly_run_of_the_report…`, `…every_surface…` (W1/D1/H4/H1), `…archive…`, `…walk_forward…` (H1/W1, baru dan arsip), `…contamination…`, `…study_ranking…`, `…coarse_data…` | Arsip tanpa `last` dibatasi konservatif, bisa menutup lebih banyak. Riwayat sebelum `start` run tidak dinilai (lihat bawah) |
| 4 | P1 `Lab.freeze` di luar kunci | Diperbaiki | `…two_freezes_of_one_draft…`, `…two_writers…`, `…temporary_left_behind…`, `…failed_write…`, `…second_partition…` | Kunci segel dipegang selama plan dan tulis partisi: jawaban berangka lain antre, lewat 60 detik menjadi 503. Proses yang dibunuh bisa meninggalkan berkas `.tmp` (tidak dipakai) |
| 5 | P1/P2 jawaban tersalip segel (`carries_results`) | Diperbaiki | `…error_of_an_attempt…`, `…error_of_a_study…` (3), `…plan_answer…` (submit ulang, run, cancel), `…cancelled_job…` | Jawaban error tulis ditolak 409 bila ada segel baru pasar mana pun; pesannya "mungkin sudah tersimpan" juga untuk permintaan yang tidak menyimpan apa-apa |

Bukti merah lalu hijau: commit `e77dad0` berisi tes saja; di situ 42 merah dan 14 kontrol lulus. Sesudah perbaikan
semuanya lulus. Tes yang ditambah sesudahnya juga dilihat merah dulu. Mutasi: tanpa cek ulang Paper di bawah kunci, dua
tes "freeze lebih dulu" gagal; tanpa kunci `freeze`, tes freeze ganda gagal (hash partisi pemenang tertimpa).

## Catatan lama

| Catatan | Status | Alasan |
|---|---|---|
| P2 audit `migrated_from` terlewat saat retry sesudah commit | Diperbaiki | Retry yang menemukan anak yang sama menulis `created`, `migrated`, `migrated_from` yang belum ada. Bila mesin atau dependensi berubah sebelum retry, anak itu tidak dipilih lagi dan entrinya tetap hilang |
| P2 render race `plan_run`, `plan_cancel`, `cancel_job` | Diperbaiki | Body dibangun di bawah kunci segel (kontrak lama: jawaban yang urutannya sebelum freeze tetap memuat teks) |
| D15: freeze ↔ `POST /api/selection` di luar kunci | Diperbaiki | Cek tumpang tindih dan insert study kini di bawah kunci yang sama dengan freeze (`Store.add_study(check=…)`) |

## Pilihan yang berbeda dari atau melampaui saran

- **Akhir rentang = `last` + panjang bar dasar − 1**, bukan `max(end, last)`. `last` adalah open bar terakhir; pada data
  H1 atau D1, bar itu memuat data jauh sesudahnya.
- **Arsip tanpa `last`**: record lengkap dibaca; kalau tetap tidak ada, batasnya akhir candle yang dihitung dengan
  `aggregate()` (bukan durasi nominal + margin), dipotong `end` yang diminta. Tidak bisa dipastikan → rentang terbuka.
  Batas yang sama dipakai replay SL, temuan, dan variasi entry supaya arsip tidak membaca melewatinya.
- **Error tulis**: satu aturan di middleware (semua status ≥ 400 diperiksa) alih-alih sensor per route, sehingga route
  POST baru ikut tertutup.
- **Paper**: perintah pada attempt tersegel ditolak, bukan dijalankan dengan status disamarkan; tidak ada order nyata.
- **Import yang commit-nya lebih dulu dijawab 200**, bukan 409: datanya memang tersimpan sebelum segel.
- **Study seleksi** (ditemukan review): `development.end` juga open candle; `lock`, `evaluate-final`, dan audit kini
  memeriksa periode pengembangan.
- **Kontaminasi** membandingkan pasar kanonik (`GOLD` = `XAUUSD`).
- **Tes lama diubah**: `test_a_legacy_export_without_a_symbol` menuntut segel 1 ms sesudah `end` data H1 membiarkan run
  terbuka. Batasnya kini akhir bar terakhir (dua kasus: di dalam dan sesudah bar).

## Sisa risiko yang tidak diperbaiki

- (Sudah diperbaiki sesudah `d2bc502`, lihat bagian Prove It Works di bawah.) Riwayat pemanasan indikator atas
  periode tersegel.
- Teks error di luar Lab (job backtest/sweep, eksperimen gagal) tidak disensor bila segelnya sudah ada.
- Berkas yang diunduh sebelum segel dan byte yang sedang terkirim tidak bisa ditarik. Antrean kunci FIFO hanya dalam
  satu proses.

## Tes

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust release) | 1186 lulus, 0 gagal |
| `DICKMOVE_RUST_ENGINE=0 pytest server` | 1118 lulus, 31 dilewati, 0 gagal |
| `cargo test --workspace --release --locked` | 28 lulus |
| typecheck, Vitest, Vite build | bersih, 142 lulus, lulus |
| Playwright umum / diag | 29/29, 1/1 |

Playwright menimpa screenshot `docs/paper/bukti/`; berkasnya dikembalikan, tidak ikut di-commit.

## Review

Satu reviewer segar membaca diff. Tidak ada P0 baru atau deadlock. Ditemukan dan sudah diperbaiki: ranking study
seleksi bocor lewat `lock` dan audit, batas run terlalu rendah pada data kasar, kontaminasi alias, serta dua kelompok
tes yang lolos di kode lama. Perintah Paper yang ditolak dipertahankan (lihat di atas). **Perbaikan sesudah review tidak
direview ulang.**

## Lanjutan: empat kegagalan Prove It Works pada `d2bc502`

Acuan: laporan Prove It Works Elli atas `d2bc502`. Before = `d2bc502218a65e2a661b94cec1aca733dc6e7a2e`, after = SHA
kode `c53464a5a0f5ce4e741b44dc3dce855e6262c35c`. Data sintetis saja; tanpa merge, rilis, promosi, holdout asli, broker, atau order.

### Matriks sebelum/sesudah

| Kriteria | Sebelum (`d2bc502`) | Sesudah | Tes (`server/tests/test_prove_it_d2bc502.py`) |
|---|---|---|---|
| P0 indikator sesudah `final_end`, pasangan A(2000)/B(9000) | berbeda: 2000.0 vs 8125.0 | identik: 2000.0 vs 2000.0 | `…indicator_after_a_seal…` |
| P0 `ctx.tf` sesudah `final_end` | berbeda: 0 vs 1 trade | identik: 0 vs 0 | `…higher_timeframe…`, `…walk_forward_after…`, `…report_of_a_run…` |
| P0 bar H1 kasar: POST backtest `end` = segel − 1 ms | 200, `exit_price` 7777, run tersimpan | 403, tidak tersimpan | `…never_takes_the_bar…` (end eksplisit dan terbuka) |
| P0 bar H1 kasar: POST indikator | 200 memuat 7777 (eksplisit dan terbuka) | eksplisit 403; terbuka berhenti di bar 09:00 | `…explicit_end…`, `…open_ended…`, `…replay…` |
| P1 Paper: unggah ulang segmen tersegel | 200 `duplicate` + metadata | 403, hanya `detail` | `…import_into_a_sealed_attempt…` |
| P1 Paper: segmen baru ke attempt tersegel | 200 `quarantined`, tersimpan | 403, tidak tersimpan | sama, plus `…duplicate_is_not_confirmed…` |
| P1 `censor_study`: `final.candidate`/`params` | `0` / `{'step': 4.0}` | `None` / `None`, juga di ringkasan dan ekspor | `…no_surface_names…` |

Probe Elli (`probe_d2bc502_new_bugs.py` dan `prove_it_works.py`) dijalankan pada salinan `git archive` kedua SHA:
empat kriteria yang gagal (lima baris di matriksnya) lulus, 21/21 lulus di after. Label kolom skrip itu masih menyebut
SHA lama. Merah lalu hijau: `efa2c09` berisi tes saja (21 server dan 1 web merah, 6 kontrol lulus).

### Ditemukan reviewer dan diperbaiki (tes merah dulu)

Tes dan perbaikannya ada dalam commit yang sama (`4ca725c`, `549045e`, `c53464a`); merahnya dilihat dengan
menjalankan tes pada kode sebelumnya, tidak tercermin di riwayat commit.

- Regresi dari perbaikan ini sendiri: study seleksi pada data dasar H4/D1 ditolak segelnya sendiri, sehingga segelnya
  tidak pernah lepas. Jendela kini berhenti satu bar dasar sebelum periode final.
- Run final masih menyebut parameternya; riwayat `ctx.tf` sebelum `development.start` tidak dinilai; job eksperimen
  dan `cost-sensitivity` atas run tertutup masih dilepas; angka final run masih tampil di tampilan study.
- Run lama terlalu banyak ditolak: batasnya kini bar pertama dataset.

### Perubahan perilaku yang perlu diketahui

- Segel di belakang rentang **memotong riwayat**, bukan menolak: hasil run sesudah segel bisa berbeda dari sebelumnya.
- Indikator dengan `end` terbuka yang mulai sesudah segel kini mengembalikan data (dulu kosong).
- Run lama yang memakai `ctx.tf` (atau tidak mencatatnya) tertutup bila ada segel di riwayatnya; diagnosis,
  entry-exit, dan temuan tertutup untuk run lama walaupun tidak memakai `ctx.tf`.
- Study yang diranking sebelum perubahan ini tidak mencatat riwayatnya, jadi dianggap melihat sampai bar pertama,
  walaupun tidak memakai `ctx.tf`. Segel sebelum `development.start` menyembunyikan rankingnya dan menolak `lock`;
  bila segel itu permanen (holdout Lab), study itu tidak bisa sampai evaluasi final dan segelnya tidak lepas.
- Saat development tersegel, `final.run_id`, `metrics`, `expectancy`, dan `error` juga disembunyikan.

### Sisa risiko

- Salinan parameter terpilih (run varian eksperimen atas run final, atau backtest manual yang sama) tetap terbuka.
- Gerbang run membaca semua study per baris daftar; biayanya tidak diukur.
- Data H4 ke atas: kelonggaran satu jam untuk pergantian jam bisa membuang, atau menolak (403) pada POST dengan `end`
  di bar itu, bar yang berakhir tepat di batas.

### Tes

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust release) | 1220 lulus, 0 gagal |
| `DICKMOVE_RUST_ENGINE=0 pytest server` | 1152 lulus, 31 dilewati, 0 gagal |
| `cargo test --workspace --release --locked` | 28 lulus |
| typecheck, Vite build, Vitest | bersih, lulus, 144 lulus |
| Playwright umum / diag | 29/29, 1/1 |

### Review

Satu reviewer segar membaca diff, lalu membaca ulang tiap perbaikan sesudahnya (tiga putaran). Putaran pertama: empat temuan
terkonfirmasi dan satu minor. Putaran kedua: dua kebocoran sisa. Putaran ketiga: keduanya tertutup, dan perbaikan teks
UI terakhir dikonfirmasi. Koreksi dokumen dari putaran terakhir sudah diterapkan; koreksi itu tidak dibaca ulang.
