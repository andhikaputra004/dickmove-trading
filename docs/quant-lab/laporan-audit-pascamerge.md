# Laporan perbaikan audit pascamerge Quant Lab

Base `2e87d14` (origin/main), branch `Andhika/quant-lab-audit-pascamerge`. Semua data sintetis; holdout asli, data
pengguna, dan broker tidak disentuh. Commit kode terakhir: `328a03736e426e9a56416efbc761f2cb33b9f6cb`.
Tes baru: `server/tests/test_audit_pascamerge.py` (sebelum perbaikan: 23 merah dari 39 kasus awal).

## Status per kasus

| Kasus | Status | Bukti | Sisa risiko |
|---|---|---|---|
| P0 riwayat draf Q8 lintas versi | Selesai | `natural.py` auditor, DB dibuat kode `f14d4ce`: sebelum perbaikan n=453, Δ, CI, fill tetap terbaca sesudah segel; sesudahnya `after seal None`. Juga lulus: kontrol satu versi, induk + anak migrasi, alias GOLD, keluarga campuran, sumber hilang atau tanpa rentang. Seluruh respons identik saat angka tersegel diubah | `action` (draf/abstain) tetap terlihat. Protokol anak yang sudah disimpan memuat perubahannya. Keluarga campuran: draf sumber terbuka terbaca tetapi tidak bisa disimpan |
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

## Review

Satu reviewer segar membaca diff (terutama lewat baca kode; tidak mengulang suite atau probe lintas versi): tidak ada
jalur bocor. Lima temuan: empat diperbaiki (studi metode lama tidak ditandai, abstain tanpa bukti ikut ditahan, stres
memakai hari berbeda, pesan saat tanpa batch), satu dicatat sebagai sisa risiko (`action`). Perbaikan sesudah review
tidak direview ulang. Ekspor proyek dan tabel rencana tidak diperiksa reviewer (diff tidak mengubah kode ekspor).

## Yang perlu diperhatikan

- `stats.py` dan `runner.py` berubah: hash mesin berubah, protokol beku lama harus "Migrasi mesin" (tiap migrasi
  menambah satu pembanding Holm). Hasil `batch-t-v1` kini `insufficient` dengan p = 1.
- Modul Rust tidak berubah.

## Tes (kode final)

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust) | 980 lulus |
| `pytest server` (`DICKMOVE_RUST_ENGINE=0`) | 912 lulus, 31 dilewati |
| `cargo test -p dickmove-core` | 28 lulus |
| typecheck, Vitest, Vite build | lulus, 137 lulus, lulus |
| Playwright umum / diag | 28 lulus / 1 lulus |
