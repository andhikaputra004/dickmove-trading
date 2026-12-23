# Laporan perbaikan audit ulang Quant Lab

Base `f14d4ce` (origin/main), branch `Andhika/quant-lab-audit-ulang`. Semua data sintetis. Tes baru:
`server/tests/test_audit_reaudit.py` (27 kasus; pada kode `f14d4ce` 21 merah, 6 kontrol positif/pelindung lulus).

## Status per kasus

| Kasus | Status | Bukti | Sisa risiko |
|---|---|---|---|
| P0 p tersegel lewat Holm | Selesai | p tersegel 0,001/0,02/0,9 → view, manifest, katalog, studi Q7 lama dan verdict identik; p terbuka 0,03 → 0,06. Rantai segel murni HTTP (560/540 hari): p Holm = 2 × p | Koreksi konservatif. `input_sha256` draf lama masih hash atas p lama (tak praktis dibalik). Berkas yang diunduh sebelum segel di luar jangkauan |
| P1 ekspor legacy | Selesai | Run tanpa `symbol`: JSON, Markdown, ringkasan tersensor bila tersegel, terbaca bila terbuka. Eksperimen dengan variant hilang tanpa metadata: detail 403, daftar tanpa angka | Tidak diketahui apakah rekaman demikian ada di instalasi nyata. Label X-Ray run lama masih nama strategi (label saja) |
| P1 anggota keluarga ganda | Selesai | Q7 tunggal `p_adj = p`; XAUUSD/GOLD = 1 pengujian di view, Q7, `confirmatory_tests`; sesudah migrasi semua jalur sepakat | Versi hasil migrasi sengaja dihitung sebagai pengujian baru; data beda satu byte dianggap berbeda |
| P1 promosi dan label | Selesai | Plan insufficient: `complete` true, `promotable` false. Fixture kuat: `descriptive` di view, manifest, plan, katalog, draf, Q7. Studi buatan `891efcf` (p 0,01661 tanpa peringatan) kini bertanda deskriptif. Playwright memeriksa label UI | Konsumen API luar harus memakai `complete`/`promotable` baru. CSV tidak memuat CI/p |
| P2 galat di sekitar nol | Selesai | t = 0, ±1e-12, ±1e-9, ±1e-200: hingga, simetris, ≈ 0,5; t besar dan inf tidak crash; cocok dengan bentuk tertutup df = 1 | – |

## Kalibrasi null

`batch-t-20`, 5000 keluarga × 5 per skenario. FWER (target 5%):

| Skenario | Praregistrasi, seed 192 | Konfirmasi, seed 20261223 | Simulasi auditor, seed 192 |
|---|---:|---:|---:|
| IID | 5,00 ± 0,60 | 4,88 ± 0,60 | 5,00 ± 0,60 |
| AR 0,5 | **6,10 ± 0,66** | 5,64 ± 0,64 | **6,24 ± 0,67** |
| Heteroskedastik | 4,42 ± 0,57 | 4,22 ± 0,56 | 4,74 ± 0,59 |
| Gap | 5,82 ± 0,65 | 5,12 ± 0,61 | 5,00 ± 0,60 |

Gagal (sama seperti sebelumnya): mode tetap deskriptif, `review` mati, tidak ada promosi inferensial.

## Yang perlu diperhatikan

- `stats.py` berubah, jadi hash mesin berubah: protokol beku lama harus "Migrasi mesin". Tiap migrasi menambah satu
  pembanding Holm.
- Tes lama `test_lab_plans.py` menuntut `promotable` true untuk hasil insufficient; diganti `complete`.
- Modul Rust tidak berubah.

## Tes

| Perintah | Hasil |
|---|---|
| `./test.sh`: `pytest server` (Rust) | 937 lulus |
| sama: typecheck, Vitest, Vite build | bersih, 137 lulus |
| sama: Playwright umum + diag | 28/28 + 1/1 |
| `DICKMOVE_RUST_ENGINE=0 pytest server` | 869 lulus, 31 skip |
| `cargo test --release --locked` | 28 lulus |

`pytest server` di kedua jalur diulang pada kode dan tes final.

## Review

Satu reviewer segar membaca diff. Temuan: `t_tail` crash pada |t| sangat besar (regresi perbaikan ini, sudah
diperbaiki dan dites). Tidak ditemukan sisa kebocoran P0/P1. Dua nit tidak diubah: studi Q7 lama memakai p resampling
miliknya sendiri sementara view percobaan metode lama membaca p = 1; label X-Ray di atas.

## Batasan

Tidak ada klaim edge. Holdout asli tidak dibuka, broker tidak dihubungi, data pengguna tidak disentuh, Forward Paper
Trading tidak dimulai. Helper `server/app/instruments.py` untuk instrumen asing tanpa kurs tetap 1.
