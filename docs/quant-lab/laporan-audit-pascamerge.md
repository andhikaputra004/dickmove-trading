# Laporan perbaikan audit pascamerge dan pra-merge Quant Lab

Base `2e87d14`, branch `Andhika/quant-lab-audit-pascamerge`; `origin/main` `e247484` (Paper P0–P2) sudah di-merge ke
branch tanpa konflik. Semua data sintetis; holdout asli, data pengguna, dan broker tidak disentuh.

## Audit pra-merge `434cceb` (putusan: tahan merge)

Tes: `server/tests/test_audit_premerge.py`. Dua riwayat dibentuk **sebelum** draf ada, di dua database, dengan `uuid4`
dan jam dibekukan; respons dibandingkan utuh tanpa normalisasi.

| Kasus | Status | Bukti | Sisa risiko |
|---|---|---|---|
| P0 klaim Holm mengungkap urutan p | Selesai | Data alami (`test_api`/`test_pair`) dan p ditanam (`test_probe::test_hash`): riwayat, audit, simpan identik; klaim non-p tetap | Draf/bukti p buatan kode lama tidak lagi mengulang p |
| P1 status abstain/draft | Selesai | `test_meta` untuk mesin rules dan local-model: `withheld` / `assist_withheld`, tanpa model, reviewer, anak; audit internal utuh | Protokol anak yang sudah disimpan tetap ada |
| P1 populasi estimasi | Selesai | Pembalikan tanda (`check.py`, `q7.py`): di estimator, Q7, Q10, percobaan, manifest, klaim Q8; komponen UI (Vitest) + Playwright | Hari pendek tetap dikeluarkan (D48); hasil metode lama tidak punya populasi |
| Unit cakupan | Selesai | Dinyatakan per keluarga di `kalibrasi.md` | – |
| Reviewer: daftar studi memberi hash deret tersegel | Selesai | Dua riwayat: daftar identik, tanpa `sources` | – |
| Reviewer: panggilan model gagal vs dilewati | Selesai | Dua riwayat identik | – |
| Reviewer: sensitivitas batch bisa mengecualikan jumlah hari lain | Selesai | UI menulis hari dikecualikan per panjang batch | – |

Reviewer segar: tidak menemukan jalur lain lewat drafts, save, evidence, audit, atau plans; attempts, ekspor, plans, dan
UI diperiksa lewat baca kode. Tiga perbaikan atas temuannya tidak direview ulang.

## Tes (kode final, sesudah merge `origin/main`)

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust) | 1068 lulus |
| `pytest server` (`DICKMOVE_RUST_ENGINE=0`) | 1000 lulus, 31 dilewati |
| `cargo test -p dickmove-core` | 28 lulus |
| typecheck, Vitest, Vite build | lulus, 141 lulus, lulus |
| Playwright umum / diag | 29 lulus / 1 lulus |

Kode yang diuji: `d94f643cd0310f24bb2a2b992842195b1fedf20a`; commit sesudahnya hanya dokumen.

## Audit pascamerge `2e87d14`

### Status per kasus

| Kasus | Status | Bukti | Sisa risiko |
|---|---|---|---|
| P0 riwayat draf Q8 lintas versi | Selesai | `natural.py` auditor, DB dibuat kode `f14d4ce`: sebelum perbaikan n=453, Δ, CI, fill tetap terbaca sesudah segel; sesudahnya `after seal None`. Juga lulus: kontrol satu versi, induk + anak migrasi, alias GOLD, keluarga campuran, sumber hilang atau tanpa rentang. Seluruh respons identik saat angka tersegel diubah | (diperketat di audit pra-merge) Protokol anak yang sudah disimpan memuat perubahannya. Keluarga campuran: draf sumber terbuka terbaca tetapi tidak bisa disimpan |
| Sumber terbuka mesin lama | Selesai | Klaim selain p tetap terbaca, p usang hilang, simpan ditolak 409 | – |
| P1 batch per domain | Selesai (`batch-t-v2`) | Tes indeks: tidak ada batch melintasi domain atau fold, tiap batch ≥ 20 hari; `[4,16]×25` kini tanpa CI | Domain pendek dibuang (estimand berubah); data bergap rapat tidak punya inferensi |
| P2 df = 1 ekstrem | Selesai | t = 1e8…1e308 galat relatif ≤ 1e-12 terhadap atan(1/t)/π; monoton dan simetris untuk df 1..999 | – |
| Holm p tersegel | Dipertahankan | Tes audit ulang + probe `test_extra.py`: 0,042 sama | Koreksi konservatif |
| Ekspor legacy | Dipertahankan | Simbol lain terbuka; GOLD tersegel; batas tepat tersegel, +1 ms terbuka; dataset hilang tertutup | – |
| Dedup Q7 | Dipertahankan | Alias = 1 pengujian di view, studi, plan; `cross.py` p 0,02659 sesuai D32 | – |
| Label dan larangan promosi | Dipertahankan | `test_labels.py` + suite; `CALIBRATED = False` | – |
| Galat sekitar nol | Dipertahankan | Tes audit ulang hijau | – |
| Peringatan pembanding + 1/(R+1) | Selesai | Dihapus (p Q7 analitik), juga dari studi tersimpan | – |

## Kalibrasi baru (v2), terpisah dari praregistrasi v1

Praregistrasi [v2](kalibrasi-praregistrasi-v2.md) di-commit (`90d98ca`) sebelum simulasi; 5000 keluarga × 5 per skenario.
Hasil v1 tidak diubah.

| Skenario | FWER seed 31001 | Hasil | FWER seed 31002 | Hasil |
|---|---:|---|---:|---|
| iid | 5,12 ± 0,61 | lolos | 4,84 ± 0,59 | lolos |
| ar | 5,86 ± 0,65 | **gagal** | 5,14 ± 0,61 | lolos |
| hetero | 4,78 ± 0,59 | lolos | 5,28 ± 0,62 | lolos |
| gap | 100% ditahan | **gagal** | 100% ditahan | lolos (formal saja) |
| short | 4,90 ± 0,60 | lolos | 5,54 ± 0,63 | **gagal** |

**Gagal di kedua tahap.** Mode tetap deskriptif, `review` mati. Rincian di [kalibrasi.md](kalibrasi.md).

## Yang perlu diperhatikan

- `stats.py`, `runner.py` berubah: protokol beku lama harus "Migrasi mesin" (tiap migrasi menambah satu pembanding
  Holm). Hasil `batch-t-v1` terbaca `insufficient`, p = 1.
- `CALIBRATED = False`: deskriptif saja, promosi mati, holdout asli tetap tertutup.
