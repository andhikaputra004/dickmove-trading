# Laporan perbaikan audit Quant Lab Q1–Q10

Base `891efcf` (origin/main), branch `Andhika/quant-lab-audit-fix`. Semua data sintetis.

## Status per temuan

| Temuan | Status | Bukti | Sisa risiko |
|---|---|---|---|
| A | Selesai | `test_audit_access.py`: 7 jenis job ditolak 403 sesudah freeze, tetap 200 di rentang dev; freeze di tengah hitungan juga 403 | Berkas yang diunduh sebelum freeze di luar jangkauan |
| B | Selesai | Keenam jalur bebas sentinel; validasi tidak ditulis; X-Ray campuran ditolak; ekspor dev lolos. Juga tampilan studi seleksi | Jalur baru harus memakai `Gate` |
| C | Selesai | Tes migrasi; uji nyata: protokol buatan kode `891efcf` dimigrasi dan dijalankan kode baru (Rust dan Python) | Tiap migrasi menambah satu pembanding Holm |
| D | **Gagal kalibrasi → diturunkan ke deskriptif** | [kalibrasi.md](kalibrasi.md); `review` tidak bisa muncul | Belum ada metode promosi |
| E | Selesai | Fixture −9/+11 500 domain: `insufficient`, tanpa CI; deret kontinu tetap dihitung. Fixture diuji pada fungsi, bukan CSV penuh | Ambang domain adalah pilihan, bukan hasil kalibrasi |
| F | Selesai | `bos = unknown` sampai bar ke-8; mutasi bar 2–8 tidak mengubah tampilan bar 1; overlap per horizon | CI IC belum dikalibrasi |
| G | Selesai | XAUUSD/GOLD: `reserved, duplicate`; harga atau aturan beda tetap `reserved` | Data yang beda satu byte dianggap berbeda |
| H | Selesai | Level minimum 0,30, stop-out terjadi, urutan input tak berpengaruh, Python = Rust | Urutan intrabar tetap asumsi |
| I | Selesai | DE40 tanpa kurs: 400; kurs 1 → 10 membuat PnL 10× | Mesin tunggal tanpa `fx_rate` masih 1 |
| K | Selesai | Akar masalah terbukti; 20/20 ulangan dengan refresh tertunda | – |

Audit tidak memiliki temuan J.

## Akar masalah K

`run()` menunggu respons POST, bukan pembaruan daftar. Saat klik pertama daftar berisi 1 run (`ma_cross`). Refresh lalu
menaruh `donchian` di atas, sehingga `nth(1)` mengenai `ma_cross` yang sama dan melepas centangnya: `Bandingkan (0)`.
Dibuktikan dengan probe yang menunda GET riwayat 1,5 detik (gagal pasti) dan mencetak baris sebelum dan sesudah klik.
Sebelum diperbaiki: 4 dari 6 gagal. Tes kini mengimpor datanya sendiri, menunda refresh, dan memilih per ID.
`diagnosis.spec` hanya jalan di `playwright.diag.config.ts`; `test.sh` menjalankan keduanya.

## Tes

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust) | 910 lulus |
| `DICKMOVE_RUST_ENGINE=0 pytest server` | 842 lulus, 31 skip |
| `cargo test --offline` | 28 lulus |
| `./test.sh` (semua di atas kecuali jalur Python dan cargo) | hijau pada kode final |
| `npm run typecheck`, `vitest` | bersih, 137 lulus |
| `playwright test` + konfigurasi diag | 28/28 + 1/1 |
| Tes audit baru terhadap `891efcf` | 18 merah, 1 lulus (kontrol positif), 1 skip |

## Benchmark dan paritas

Apple arm64 12 core, Python 3.9.6, build release. Beda float terbesar 0 untuk percobaan dan rekening bersama.
Percobaan 100 ribu M1: hitung hangat Python 0,033 s, Rust 0,010 s. Rekening bersama 10 simbol × 1 juta M1: Python
1,41 s, Rust 0,33 s (4,3×). Inferensi baru tidak memakai resampling, jadi tidak punya kembaran Rust.

## Review

Ditinjau sendiri (tugas melarang subagent). Temuan tinjauan: segel yang muncul di tengah hitungan belum menutup
jawaban walk-forward, sweep, multi-timeframe, sensitivitas biaya dan turunan run; sudah diperbaiki.

## Batasan

- Tidak ada klaim edge; semua CI dan p deskriptif.
- Holdout asli tidak dibuka, broker tidak dihubungi, data pengguna tidak disentuh.
- Modul Rust di checkout utama perlu dibangun ulang sesudah merge.
