# Laporan: lima rekomendasi Retro Matt Pocock

Branch `Andhika/quant-lab-retro`, di atas `6baa1b6834f8949cf899e2aa7135bd7d1131bc65`
(`origin/Andhika/quant-lab-temuan-d65dbb6`). Tidak ada merge, rilis, promosi, holdout asli, broker, atau order.
Semua data sintetis. Kalibrasi tetap `batch-t-v2`, `CALIBRATED = False`, v3 nonaktif.

Kode yang diuji CI: `afbef75addb21163a779fa5f4e834d2c8e60bed4`. Sesudah commit itu hanya laporan ini yang berubah.

## Perubahan kode produksi (untuk uji ulang)

Kode produksi berbeda dari `6baa1b6` **hanya pada sensor anomali di laporan impor**, commit `bc485e6`
(tes merah lebih dulu di `b41b09c`). `rust/` tidak berubah.

| Berkas | Baris | Isi |
|---|---|---|
| `server/app/main.py` | 420-438, dipakai di 418 dan 442 | `shown_dataset()` untuk `POST` dan `GET /api/datasets` |
| `web/src/ImportDialog.tsx` | 12-37, 117 | komponen `ImportReport` dipisah, ditambah satu kalimat |
| `web/src/api.ts` | 15-16 | `bad_ticks?: number \| null`, `anomalies_sealed?: boolean` |

Masalahnya sudah ada sebelum branch ini: `GET /api/datasets` menampilkan harga OHLC bad tick dari periode tersegel.

Perilaku sekarang, bila dataset menyentuh segel:

- Bad tick yang jendela ±10 barnya menyentuh segel tidak ditampilkan. Respons memuat `anomalies_sealed: true`.
- Bila daftar anomali terpotong (lebih dari 50), tidak ada bad tick yang ditampilkan dan `bad_ticks` bernilai `null`.
- Peringatan offset jam tetap ditampilkan.
- Unggahan tidak ikut aturan 409 untuk segel yang dibuat saat request berjalan.

## Hasil per poin

### 1. Tes invarian segel (`server/tests/test_seal_invariants.py`)

Isinya: daftar semua route `/api/*` (teruji atau dikecualikan dengan alasan), dua dunia A/B yang hanya berbeda di dalam
segel, kontrol tanpa segel, tepi `GET`/`POST` di M1/H1/H4/D1, dan matriks lock untuk freeze, migrasi, seleksi,
impor Paper, dan perintah Paper (503, tanpa berkas yatim, lintas proses).

| Kode yang diuji dengan tes akhir | Gagal | Lulus |
|---|---|---|
| `d65dbb6` | 58 | 125 |
| `d2bc502` | 36 | 147 |
| `6baa1b6` | 8 (hanya kebocoran anomali) | 175 |
| branch ini | 0 | 183 |

Ketujuh celah yang disebut retro tertangkap: GET Paper, DST pada H4/D1/W1, `run.last` W1, berkas yatim `Lab.freeze`,
warmup sesudah `final_end`, `POST` H1 kasar, dan `final.candidate`.

### 2. CI dan `test.sh`

- `.github/workflows/ci.yml`: `rust`, `server-rust`, `server-python-only`, `web-e2e`.
- `test.sh`: tambah cek invarian, `cargo test --workspace --locked`, dan pytest Python murni.
- Mode Rust sungguh Rust: `DICKMOVE_RUST_ENGINE=1`, dan pytest berhenti dengan pesan jelas bila `_dickmove_rs` tidak ada.
  Bukti: tanpa wheel, exit 1. Sebelum perbaikan (`26f5dec`), tes Rust dilewati diam-diam.
- `setup.sh` membangun modul native bila `cargo` ada. `README.md` mencantumkan prasyarat dan perintah manualnya.
- `paper.spec.ts` menulis tangkapan ke folder hasil tes; `docs/paper/bukti/` hanya dengan `UPDATE_DOCS_SCREENSHOTS=1`.
- Penyimpangan dari teks tugas: `test.sh` tidak memakai `git diff --exit-code` polos. Ia membandingkan keadaan
  git sebelum dan sesudah tes, supaya bisa dijalankan pada tree yang sedang diedit. CI memakai bentuk polos.
  Diuji dengan stub: tree bersih lulus, tree kotor yang tidak disentuh lulus, tes yang menulis berkas terlacak gagal.
- `server-python-only` melewati `test_rust_parity.py`, karena berkas itu membandingkan dua mesin.
- Hook `.githooks/pre-push` tersedia tetapi tidak diaktifkan: `core.hooksPath` berlaku juga untuk worktree lain.

### 3. `scripts/check_invariants.py`

| Kode | Temuan |
|---|---|
| `d65dbb6` | 5 |
| `6baa1b6`, `d2bc502` (dengan berkas tes disalin), branch ini | 0 |

Mutasi satu baris yang tertangkap: route lab baru, durasi nominal pada batas, freeze tanpa lock, `CALIBRATED = True`,
penulisan `seal` di luar lock, dan nama `.tmp` tetap. `server/tests/test_check_invariants.py` menjaga aturannya.

Batasnya: ini pemeriksaan bentuk kode, bukan bukti perilaku. `POST` tanpa `request_end` hanya tertangkap oleh tes.

### 4 dan 5. `CODING_STANDARDS.md`, `AGENTS.md`, `kontrak-segel.md`

`CODING_STANDARDS.md` 40 baris, `AGENTS.md` 10 baris, `docs/quant-lab/kontrak-segel.md` satu halaman.
Laporan lama diperlakukan sebagai arsip. Ini dokumen; tidak ada tes yang membuktikan dokumen dipatuhi.
Keempat aturan dipakai pada pekerjaan ini, terutama "setiap commit pascareview direview lagi".

## Mutasi reviewer

Semua mutasi berikut lolos pada satu putaran, lalu ditutup dengan tes atau aturan lint. Masing-masing membuat
minimal satu tes merah: filter potong candle dihapus, penjagaan look-back dimatikan, `guard_choice` saat rilis,
`censor_audit` dilewati, cabang `final_period`, penjaga `evaluate-final`, anomali tidak disaring, pilihan `run_sealed`,
tepi bawah jendela ±10 bar, penanda `anomalies_sealed` hilang, peringatan offset dibuang, dan bentuk alias di lint.

Dibiarkan terbuka, dengan alasan:

- `guard_choice` di dalam `guard_look_back` hampir ekuivalen: rentang look-back sudah mencakup periode development,
  jadi menghapusnya tidak mengubah hasil pada kasus yang bisa dibentuk tes.
- Lint tidak mengenali metode privat yang diimpor sebagai nama polos, karena Python tidak bisa mengimpor metode begitu.

## Review

Reviewer baru di tiap putaran.

| Putaran | SHA | Temuan |
|---|---|---|
| 1 | `26f5dec` | 1 P0, 3 P1, 3 P2, 2 nit |
| 2 | `1a40857` | 3 P2 dan nit |
| 3 | `f56b220` | 2 nit |
| 4 | `944c15d` | 1 P1 (`setup.sh` memperingatkan juga saat build berhasil) |
| 5 | `88affd7` | bersih |
| 6 | `fb8bf1f` | 2 nit di laporan (keterangan angka rollback, satu nomor baris) |
| 7 | `ee94857` | bersih |

Commit sesudah `ee94857` direview lagi sebelum laporan penutup tugas dikirim.

P0 putaran 1: 39 probe "403" kosong, karena holdout Lab juga menutup simbol yang dipakai probe.

## Bukti lokal dan CI

**Lokal** (macOS, clone baru pada `0d6f97e`): `./setup.sh` lalu `./test.sh`, exit 0, `git status` kosong.

| Suite | Hasil |
|---|---|
| `check_invariants` | 0 temuan |
| `cargo test` | 28 lulus |
| pytest mode Rust | 1432 lulus, 0 dilewati |
| pytest Python murni | 1364 lulus, 31 dilewati |
| Vitest | 146 lulus |
| Playwright umum dan diag | 29 dan 1 lulus |

**CI GitHub Actions** (dibaca lewat API publik):

- Run pertama `51498854851` (`88affd7`): keempat job **gagal** di `setup-python`. `ubuntu-latest` sudah Ubuntu 26.04
  dan tidak punya Python 3.9. Perbaikan: pin `ubuntu-24.04` (`0d6f97e`).
- Run kedua `51498998521` (`0d6f97e`): `rust`, `server-rust`, `server-python-only`, `web-e2e` **semuanya sukses**.
  <https://github.com/andhikaputra004/dickmove-trading/actions/runs/51498998521>
- Run `51504916613` (`ee94857`, hanya mengubah laporan ini): `web-e2e` **gagal** di `npx playwright test`; tiga job
  lain sukses. Tes yang gagal tidak diketahui: log butuh login dan tidak ada artifact.
  Empat kali jalan lokal di bawah beban CPU semuanya lulus 29/29. Anggap ada satu tes flaky yang belum ditemukan.
- Run `51508678473` (`afbef75`): keempat job **sukses**. Commit itu menambah reporter `github`, sehingga kegagalan
  berikutnya menyebut nama tes di anotasi run.
- Peringatan tersisa: Node 20 usang pada action.

## Rollback

Menurut penilaian rilis pada `26f5dec`: rollback ke `d65dbb6` mengembalikan 18 kegagalan segel dan menolak (409)
attempt pada protokol buatan kandidat. Jadi rollback hanya untuk darurat.
Angka 18 itu dari 23 kriteria penilaian rilis; angka 58 di tabel poin 1 dihitung dari set tes yang berbeda.

## Kendala dan sisa

- Skill fase `plan-ke-pr` tidak ada di mesin ini; fase itu dijalankan manual.
- `gh` belum login; PR tidak dibuat.
- Satu kegagalan `web-e2e` di CI belum terjelaskan (lihat di atas).
- `act` dan Docker tidak tersedia, jadi workflow tidak disimulasikan lokal selain menjalankan perintahnya.
- Belum diuji: Windows, Linux di luar runner CI.
- Belum di-merge dan belum dirilis.
