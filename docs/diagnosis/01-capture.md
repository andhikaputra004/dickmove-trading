# Diagnosis 01: capture per transaksi

Tiap trade hasil backtest kini membawa data mentah untuk diagnosis. Hasil lama (PnL, harga, R, metrik, equity) tidak berubah.

## Field baru di trade
| Field | Arti |
|---|---|
| `id`, `position_id` | Nomor trade (urut tutup, mulai 1) dan nomor posisi (satu posisi bisa punya beberapa trade bila ditutup sebagian) |
| `direction` | +1 long, −1 short |
| `entry_index`, `exit_index` | Indeks bar dasar M1 tempat entry dan exit terjadi |
| `risk_price`, `risk_money` | Jarak entry ke SL awal, dan nilainya dalam mata uang akun untuk lot yang ditutup. `null` tanpa SL |
| `spread_cost`, `slippage_cost` | Biaya spread dan slippage (entry + exit) dalam mata uang akun |
| `costs_total` | spread + slippage + komisi − swap. `pnl + costs_total` = PnL tanpa biaya |
| `mfe_price`, `mae_price`, `mfe_r`, `mae_r` | Excursion terbaik/terburuk selama posisi terbuka (≥ 0), dalam harga dan dalam R. `_r` = `null` tanpa SL |
| `flags` | `no_risk`, `intrabar_ambiguous`, `resized`, `partial_exit` |

Run punya blok `capture`: `{version, legacy, trades, flagged: {flag: jumlah}, note}`. Run yang tersimpan sebelum fitur ini ditandai `legacy: true` dan tidak dihitung ulang; jalankan ulang backtest.

## Aturan MFE/MAE
Dihitung dari bar M1 antara bar entry dan bar exit, relatif terhadap harga isi. Harga bid; short dibandingkan di sisi ask (+ spread), seperti pengecekan SL/TP mesin.
- Bar penuh dihitung untuk bar di tengah. Pada bar exit hanya harga exit yang dihitung (exit di open, atau di level di dalam bar).
- Urutan high/low di dalam satu bar tidak diketahui. Bagian yang tidak bisa diurutkan dibiarkan keluar dan trade ditandai `intrabar_ambiguous` bila bagian itu bisa mengubah hasil. Contoh: SL kena di bar yang high-nya melampaui MFE sebelumnya; entry dan SL di bar yang sama; order pending terisi di dalam bar.
- Entry market: bar entry penuh. Pending terisi di gap: bar penuh. Pending terisi di dalam bar: hanya sisi yang berlanjut setelah level.

## Ekspor
`trades.csv` mendapat 12 kolom baru di ujung (`trade_id` … `flags`); kolom lama tidak bergeser. `export.json` memuat semuanya.

## Batasan
- Bergantung pada bar M1; tidak ada data tick.
- Kurs konversi biaya mengikuti kurs yang dipakai mesin untuk exit/entry.
- Posisi yang di-resize: excursion dihitung terhadap harga rata-rata akhir, ditandai `resized`.

## Menonaktifkan
Set `DICKMOVE_DIAG_CAPTURE=0` di lingkungan server sebelum start: tidak ada field baru, tidak ada blok `capture`, hasil persis sama dengan sebelum fitur. Atau revert satu commit.

## Tes
`server/tests/test_capture.py` (hitungan tangan K1.1–K1.3, regresi K1.4 terhadap fixture emas `tests/fixtures/golden_k14.json` yang dibuat dari engine main 636b5ce lewat `python tests/diag_scenarios.py write` pada commit itu).
