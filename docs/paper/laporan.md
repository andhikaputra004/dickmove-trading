# Laporan Forward Paper Trading P0–P2

Branch `Andhika/paper-trading-p0-p2`, basis akhir `origin/main` `2e87d14` (sudah di-merge). Semua data sintetis.

## Hasil per fase

| Fase | Isi | Bukti |
|---|---|---|
| P0 | Manifest JSON kanonis → `protocol_id` SHA-256 (kode mesin, dependensi, tzdata ikut), basis harga M1 bid+ask, kalender New York 17:00 dengan DST, akhir pekan, libur; ledger terpisah `paper/paper.db`; input hanya unggahan | `test_paper_protocol.py` |
| P1 | Jurnal append-only SQLite WAL/FULL, lease + fencing, rantai hash input, checkpoint ber-hash, reducer bar, detektor Lab yang sama untuk C/B, broker market/limit/stop, gap, ambigu SL/TP, komisi, swap (Rabu 3×), margin, stop-out, akun EUR | `test_paper_broker.py`, `test_paper_reducer.py`, `test_paper_service.py` |
| P2 | Impor segmen (hash berantai, duplikat no-op, tumpang tindih berbeda/mundur dikarantina, posisi melewati EOF), halaman SIMULASI LOKAL, shadow deterministik yang menunjuk event pertama berbeda, D_d berpasangan | `test_paper_service.py`, `test_paper_api.py`, `paper.spec.ts`, `bukti/01–04` |

## Matriks penerimaan brief (yang relevan)

| Baris brief | Status |
|---|---|
| Ubah input setelah t → prefix identik | Diuji |
| Satu berkas vs banyak segmen, duplikat, overlap | Diuji |
| Gap stop long/short, limit trade-through, SL+TP satu bar | Diuji |
| Swap triple, DST dua arah, akhir pekan, libur | Diuji; jeda emas tidak relevan (XAUUSD ditolak) |
| Margin, stop-out, posting tertelusur | Diuji |
| Crash sebelum commit, writer ganda, hash rusak | Diuji; **disk penuh tidak diuji** |
| Pause, stop tanpa harga, kirim ulang perintah | Diuji |
| Beda satu tick / satu event → penyebab pertama | Diuji |
| Jalur final, host asing, modul jaringan | Diuji (spy pembaca, spy socket, pindai impor) |
| Hari nol vs hilang, B−C | Diuji |
| H4/H1 bersamaan, pivot, BOS 1/8/9, sweep ganda | Lewat paritas dengan detektor Lab dan tesnya |
| Tick tepat batas, quote telat, sisi tunggal, heartbeat, sleep/reconnect, spread vs partial IOC | Di luar P0–P2 (butuh feed, P3–P4) |

## Tes

Dijalankan lokal pada kode final `28c58eb` (repo tanpa CI).

| Perintah | Hasil |
|---|---|
| `pytest server` (Rust) | 1011 lulus |
| `DICKMOVE_RUST_ENGINE=0 pytest server` | 943 lulus, 31 skip |
| `cargo test --release --locked` | 28 lulus |
| `npm run typecheck`, `vite build` | bersih |
| `vitest` | 138 lulus |
| `playwright test` + konfigurasi diag | 29/29 + 1/1 |

Satu run sebelumnya gagal karena disk penuh, bukan karena tes; `target/` worktree ini dihapus lalu diulang penuh.

## Benchmark dan paritas

Lihat [benchmark.md](benchmark.md). Ringkas: 1 juta bar 6,3 s; impor satu hari 41 ms; digest Python = Rust; lengan C
sama persis dengan mesin backtest lama. Tidak ada kernel Rust baru karena tidak ada keuntungan terukur yang dibuktikan.

## Review

Dua reviewer segar (agen lain) membaca diff. Putaran 1: 9 temuan. Putaran 2: 7 temuan, termasuk satu regresi dari
perbaikan putaran 1. Semuanya diperbaiki dengan tes, kecuali tiga perbaikan UI (tampilan basi, hasil pindah attempt,
klik ganda) yang hanya sebagian tertutup e2e. Perbaikan putaran 2 dan perbaikan 500 sesudahnya **tidak ditinjau ulang**.
Di luar review, e2e menemukan 500 intermiten (dua request pertama membuka ledger baru bersamaan); diperbaiki.

## Keputusan

[keputusan.md](keputusan.md) (P1–P16). Semua disetujui di muka.

## Batasan

- Tidak ada klaim edge. Tanpa CI, p, studi daya, atau δ terkalibrasi.
- Data berkas: tidak mengukur latency nyata. Fill = open M1 pertama sesudah keputusan + latency; urutan di dalam bar
  tidak diketahui.
- Hash dan waktu lokal tidak membuktikan kapan berkas dibuat atau bahwa tidak dipilih-pilih.
- Strategi hanya memakai order market; limit/stop baru diuji di broker. Tanpa partial fill atau kedalaman.
- Konversi hanya USD dan EUR dari kuotasi instrumen itu sendiri.
- Libur diisi lewat API (`holidays`); formulir UI belum punya kolomnya, jadi libur tak terdaftar terbaca sebagai gap.
- Shadow berjalan di proses yang sama lewat koneksi baca-saja, bukan proses terpisah.
- Rekonsiliasi model satu faktor per langkah (brief, pemeriksaan 2) belum dibuat.
- Timeline menampilkan event, belum panel H4/pivot/hitung mundur BOS.
- Ringkasan bertanda digest tersedia di `/api/paper/attempts/{id}/evidence`.
- Mengubah kode mesin membuat protokol beku lama ditolak diproses (buat protokol baru).
- Hak, alamat, dan sumber data hanya teks yang diisi pengguna; tidak diverifikasi.

## Catatan lingkungan

Disk Mac hampir penuh (±2 GiB bebas sesudah run terakhir). Ledger Paper gagal tertutup bila tidak bisa menulis,
tetapi tidak ada alarm di luar DB.
