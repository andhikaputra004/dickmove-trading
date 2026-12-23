# Laporan perbaikan audit lanjutan Quant Lab (`173db6b`)

Branch `Andhika/quant-lab-audit-lanjutan`, dari `origin/main` `173db6b0c8bdbe2d44591a647a23ee5265ae40bd`.
**Belum di-merge; rilis tetap ditahan.** Semua data sintetis. Holdout asli, data pengguna, broker, dan LLM tidak
disentuh. Keputusan: [keputusan.md](keputusan.md). Kalibrasi: [kalibrasi.md](kalibrasi.md).

## Status per kasus

Tes ada di `server/tests/test_audit_lanjutan.py`. Probe asli auditor (`test_race.py`, `test_save.py`, `legacy.py`)
juga dijalankan terhadap kode baru.

| Kasus | Status | Bukti | Sisa risiko |
|---|---|---|---|
| P0 race POST draf | Selesai | Merah di 173db6b (`rules` dan `local-model`), hijau sekarang; `test_race.py`: freeze di tengah hitungan → POST `withheld`, sama dengan GET. Freeze saat pemeriksaan terakhir menunggu jawaban selesai. Segel atas anggota keluarga saja → p, id p, dan hash hilang | Byte yang sedang terkirim tidak bisa ditarik |
| P0 simpan bersamaan freeze | Selesai | Freeze saat anak dibuat atau sesudah katalog dibaca: diurutkan, tidak menyelip | – |
| P0 model gagal sesudah segel | Selesai | Jawaban `withheld` 200, bukan error yang memberi tahu model ditanya | – |
| Katalog bukti, riwayat draf, audit | Selesai | Freeze menunggu jawaban | – |
| P1 reservasi 434cceb | Selesai (disensor, tidak ditulis ulang) | `legacy.py`: create di kode 434cceb, read di HEAD → lemah dan kuat sama (`withheld` / `assist_withheld`). Kontrol HEAD ke HEAD sama. Kedua riwayat dibanding bentuk, aksi, dan `seq`. Baris DB tidak berubah. Abstain tanpa bukti tetap terbaca | Arsip lama tersensor juga sebelum segel. Posisi entri audit bisa bergeser sesudah sensor |
| P2 anak tersimpan | Diputuskan: relasi dipertahankan | Keputusan 6; tes batas: `parent_id` dan aturan anak tetap, id draf, id bukti, hash, dan tautan draf → anak tidak tampil | Adanya anak memberi petunjuk bahwa pernah ada draf, artinya bukti saat itu cukup |
| Route angka Lab lain (reviewer) | Selesai | Percobaan, event, CSV harian, manifest, run, studi faktor: merah lalu hijau | CSV event, robustness, portfolio, dan daftar/baris studi memakai jalur yang sama tanpa tes tersendiri |
| Kunci segel kelaparan (reviewer) | Selesai | FIFO dan 503; tes | Semua jawaban berangka kini antre satu per satu. Bila freeze gagal karena timeout saat migrasi, draf anak bisa tertinggal |
| Kalibrasi | v3 lolos kriteria; **tidak diaktifkan** | Tabel di bawah | FWER ±9% pada AR(2) |

## Kalibrasi

Akar kegagalan v2: (1) varians batch-means berbias −6,7% pada AR 0,5 dengan batch 20, cocok dengan FWER teramati;
(2) domain rerata 20 hari tidak bisa membentuk batch, sehingga `gap` tanpa CI. v2 dijalankan ulang: identik dengan
tabel auditor (31001 gagal `ar`, `gap`; 31002 gagal `short`).

v3 (`prewhite-hac-v3`) dipraregistrasi di commit `5e6e73a` sebelum simulasi. 5000 keluarga × 5, kriteria tidak diubah
(FWER atas ≤ 6%, cakupan bawah ≥ 93,5%).

| Skenario | 31001 cakupan / FWER | 31002 cakupan / FWER | Hasil | 31003 (tambahan) |
|---|---|---|---|---|
| iid | 95,05±0,27 / 5,04±0,61 | 95,16±0,27 / 4,48±0,57 | lolos, lolos | lolos |
| ar | 95,25±0,26 / 4,66±0,58 | 95,45±0,26 / 3,86±0,53 | lolos, lolos | lolos |
| hetero | 95,01±0,27 / 4,56±0,58 | 95,25±0,27 / 5,12±0,61 | lolos, lolos | lolos |
| gap | 95,08±0,27 / 4,70±0,59 | 95,02±0,27 / 4,86±0,60 | lolos, lolos | lolos |
| short | 95,71±0,26 / 4,14±0,55 | 95,65±0,26 / 3,62±0,52 | lolos, lolos | lolos |

Semua angka dalam persen. Diagnosis (tidak menentukan): `ar2` FWER 9,24 / 9,54 / 9,14 dengan cakupan ±92, `ma5`
ditahan 100%.

**Keputusan untuk Andhika.** Saran: jangan aktifkan v3. Kelulusannya hanya berlaku untuk keluarga AR(1)/GARCH yang
diuji. `CALIBRATED = False`, produksi tetap `batch-t-v2`, tidak ada promosi.

## Tes

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust release) | 1096 lulus |
| `pytest server` (`DICKMOVE_RUST_ENGINE=0`) | 1028 lulus, 31 dilewati |
| `cargo test --workspace` | 28 lulus |
| typecheck, Vitest, Vite build | lulus, 141 lulus, lulus |
| Playwright umum / diag | 29 lulus / 1 lulus |

## Review

Satu reviewer segar membaca `173db6b..21a8301`. Tidak ada cacat pada draf, simpan, P1, P2, atau kalibrasi. Temuannya:
route angka lain dan kunci yang bisa kelaparan (diperbaiki), tes keluarga Holm (ditambah), dua risiko lama (dicatat di
bawah). **Perbaikan sesudah review tidak direview ulang.**

## Risiko lama yang tercatat, tidak diperbaiki

- Baca run, eksperimen, dan study seleksi di luar Lab punya pola cek-lalu-jawab yang sama (belum direproduksi).
- Cek tumpang tindih freeze ↔ study seleksi berada di luar kunci: keduanya bisa lolos bersamaan (dari baca kode).
- Audit protokol meneruskan teks `error` entri `study_failed` sesudah segel (dari baca kode).

## Verifikasi `15ed63f` (putusan auditor: tahan merge)

Tes: `server/tests/test_audit_verifikasi.py`, tambahan di `test_calibrate_v3.py`. Probe auditor (`test_extra.py`,
`test_save_order.py`, `test_daily.py::test_read[csv]`, `test_cut.py::test_read[csv]`) dijalankan pada `35dab9a`.

| Kasus | Status | Bukti | Sisa risiko |
|---|---|---|---|
| P0 CSV event dan harian | Selesai | Merah lalu hijau, jeda sebelum dan sesudah body. Probe: freeze kini menunggu (`freeze first False`), GET berikutnya 403 | Jawaban yang urutannya sebelum freeze tetap memuat angka (kontrak: body final) |
| P0 body Lab (view, event, CSV, manifest, JSON) | Selesai | Tes merender body dan memastikan kunci segel sedang dipegang | – |
| P0 candle dan replay | Selesai | Freeze selesai saat `to_candles` ditahan → 409; segel saat JSON ditulis → 409; GET berikutnya terpotong. Probe `candles` kini gagal hanya karena membaca `candles` dari jawaban 409 | UI menampilkan error sekali; muat ulang memberi data terpotong |
| P0 ekspor run di luar Lab | Selesai | `trades.csv` ditahan sesudah dibangun → 409 | Segel pasar lain juga menolak (409) |
| P1 `study_failed`, `attempt_failed` | Selesai | Marker: audit, daftar protokol, view, plan, job bersih sesudah segel; studi yang record-nya hilang juga; tabel internal utuh | Teks error di luar Lab tidak disensor |
| P2 migrasi idempoten | Selesai | 503 lalu retry: satu anak frozen, tanpa draf atau partisi yatim; gagal simpan menghapus partisi; audit gagal sesudah commit mempertahankan partisi | Server mati tepat di antara tulis partisi dan commit meninggalkan satu berkas tak terpakai |
| FIFO | Dicatat | README, keputusan 5 | Antarproses tidak FIFO |
| Toleransi v3 | Dicatat | [erratum](kalibrasi-praregistrasi-v3-erratum.md); tes skala 1e-14 | Ambang bergantung skala |
| 18 `RuntimeWarning` matmul | Positif palsu | Accelerate, NumPy 2.0.2, Apple M6: hasil sama dengan `math.fsum`; kode tidak diubah | Warning masih muncul di output tes |
| v3 | Tetap nonaktif | `stats.py` tidak berubah, `batch-t-v2`, `CALIBRATED = False` | – |

### Review kedua

Satu reviewer segar membaca `15ed63f..35dab9a`. Tidak menemukan body tersegel yang lolos. Temuannya: partisi anak
terhapus bila audit gagal sesudah commit (direproduksi), 409 sesudah efek samping pada POST, satu tes manifest yang
lulus tanpa perbaikan, dan baca SQLite di event loop. Keempatnya diperbaiki. Teks error di luar Lab dicatat sebagai
sisa risiko. **Perbaikan sesudah review tidak direview ulang.**

### Tes akhir

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust release) | 1125 lulus |
| `pytest server` (`DICKMOVE_RUST_ENGINE=0`) | 1057 lulus, 31 dilewati |
| `cargo test --workspace` | 28 lulus |
| typecheck, Vitest, Vite build | lulus, 141 lulus, lulus |
| Playwright umum / diag | 29 lulus / 1 lulus |
