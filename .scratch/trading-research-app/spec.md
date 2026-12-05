# Spec: Aplikasi riset trading pribadi

**Status:** ready-for-agent

## Problem Statement
Saya ingin meriset strategi trading dengan data saya sendiri (utama XAUUSD), dengan chart, replay, dan drawing tools seperti yang saya kenal di TradingView, plus backtest dan script quant yang bisa saya tambahkan sendiri.

## Solution
Aplikasi web lokal untuk satu pengguna: impor CSV, lihat chart multi-timeframe, replay candle, gambar di chart, dan jalankan indikator serta strategi Python dengan hasil yang tampil di chart dan laporan. Dibuat dengan kode sendiri; kode dan aset TradingView tidak disalin.

## User Stories
1. Sebagai trader, saya ingin mengimpor CSV OHLCV, supaya bisa meriset data saya sendiri.
2. Sebagai trader, saya ingin memetakan kolom, supaya format dari sumber berbeda bisa masuk.
3. Sebagai trader, saya ingin memilih zona waktu sumber, supaya candle jatuh di waktu yang benar.
4. Sebagai trader, saya ingin laporan duplikat, urutan salah, OHLC tidak masuk akal, dan gap, supaya tahu mutu data.
5. Sebagai trader, saya ingin melihat daftar dataset dan menghapusnya, supaya data tetap rapi.
6. Sebagai trader, saya ingin candlestick dengan zoom, pan, dan crosshair, supaya bisa membaca harga.
7. Sebagai trader, saya ingin berpindah M1, M5, M15, H1, H4, D1, supaya bisa analisis top-down.
8. Sebagai trader, saya ingin mengatur batas hari (default New York 17:00), supaya candle D1/H4 sesuai broker saya.
9. Sebagai trader, saya ingin data lama dimuat saat digeser, supaya histori panjang tetap lancar.
10. Sebagai trader, saya ingin indikator MA, EMA, RSI, MACD, dan volume.
11. Sebagai trader, saya ingin memilih candle awal replay, supaya bisa berlatih dari momen tertentu.
12. Sebagai trader, saya ingin play, pause, maju satu langkah, dan mengatur kecepatan.
13. Sebagai trader, saya ingin ganti timeframe saat replay dan melihat candle besar terbentuk bertahap.
14. Sebagai trader, saya ingin masa depan benar-benar tersembunyi, termasuk dari indikator, supaya latihan jujur.
15. Sebagai trader, saya ingin keluar replay dan kembali ke data penuh.
16. Sebagai trader, saya ingin menggambar trend line, garis horizontal, dan rectangle.
17. Sebagai trader, saya ingin ray, extended line, garis vertikal, parallel channel, dan Fibonacci retracement.
18. Sebagai trader, saya ingin alat posisi long/short, supaya melihat risk-reward.
19. Sebagai trader, saya ingin teks, alat ukur, dan brush, supaya bisa memberi catatan.
20. Sebagai trader, saya ingin memilih, menggeser, mengubah titik, dan menghapus drawing.
21. Sebagai trader, saya ingin drawing tersimpan per simbol dan tetap di tempat saat ganti timeframe atau reload.
22. Sebagai trader, saya ingin magnet ke OHLC, supaya titik presisi.
23. Sebagai trader, saya ingin lock, hide, undo, redo, serta mengatur warna dan ketebalan.
24. Sebagai quant, saya ingin menulis strategi Python dan menjalankannya pada rentang data terpilih.
25. Sebagai quant, saya ingin daftar trade dan penanda entry/exit di chart.
26. Sebagai quant, saya ingin SL/TP dan gap disimulasikan secara konservatif.
27. Sebagai quant, saya ingin mengatur spread, slippage, komisi, ukuran kontrak, modal, dan risiko per trade.
28. Sebagai quant, saya ingin equity curve, drawdown, net profit, win rate, profit factor, dan expectancy.
29. Sebagai quant, saya ingin riwayat run beserta parameternya, supaya bisa dibandingkan.
30. Sebagai quant, saya ingin menambah indikator atau strategi cukup dengan menaruh satu file Python.
31. Sebagai quant, saya ingin mengubah parameter script dari UI.
32. Sebagai quant, saya ingin error dan timeout script tampil jelas tanpa mematikan aplikasi.
33. Sebagai quant, saya ingin strategi tidak bisa membaca bar masa depan lewat antarmukanya, supaya hasil dapat dipercaya.

## Implementation Decisions
- Frontend React + TypeScript + Vite, chart dan overlay memakai KLineChart v10 (Apache 2.0). Backend Python + FastAPI, hanya di `127.0.0.1`.
- Candle di Parquet; drawing, dataset, dan run backtest di SQLite.
- Waktu disimpan UTC. Data dasar adalah timeframe terkecil yang diimpor.
- Satu modul agregasi timeframe dipakai chart, replay, dan backtest. Gap tidak diisi candle palsu.
- Replay: server hanya mengirim data sampai posisi replay; candle parsial diagregasi dari data dasar.
- Drawing disimpan sebagai titik (waktu, harga) per simbol.
- Overlay bawaan dipakai bila ada, sisanya overlay kustom; daftar bawaan harus dicek (Fibonacci belum terkonfirmasi).
- Strategi: `on_bar(ctx)`, hanya bar yang sudah tutup; `buy`, `sell`, `close`, SL/TP, parameter.
- Order market terisi di open bar berikutnya. SL/TP diperiksa pada data dasar; jika keduanya kena dalam satu bar dasar, SL lebih dulu. Gap melewati level terisi di open.
- Script berjalan di proses terpisah dengan timeout. Ini bukan sandbox keamanan: script punya akses penuh ke komputer.

## Testing Decisions
- Test hanya menilai perilaku luar.
- Seam utama: HTTP API server (pytest + test client), dengan dataset kecil buatan yang hasilnya bisa dihitung manual.
- Test wajib: zona waktu, agregasi, anti-lookahead (mengubah data sesudah bar N tidak mengubah hasil sampai N), candle replay sama dengan agregasi data terpotong, aturan pengisian order.
- Seam kedua: sedikit test Playwright untuk impor, replay, dan menggambar lalu reload.
- Belum ada prior art karena repo kosong; tiket 01 menetapkan polanya.

## Out of Scope
Live trading, koneksi broker, data realtime, login/multi-user, mobile, Pine Script, backtest tick-level, portofolio multi-simbol, optimizer parameter, order manual saat replay, menyalin kode TradingView.

## Further Notes
Perilaku dirancang dari cara kerja fitur yang umum, bukan dari reverse engineering TradingView.
