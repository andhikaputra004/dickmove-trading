# Diagnosis 04: entry & exit

Bagian "Entry & exit" di tab Diagnosis.

## Pakai
- Otomatis: tabel efisiensi SL/TP, ringkasan waktu entry vs sinyal, dan jembatan bruto → neto.
- **Jalankan stress biaya (mesin)**: memakai `cost-sensitivity` yang ada (biaya 0× dan 1×, swap on/off) dan membandingkan bruto mesin dengan bruto jembatan. Selisih = efek jalur (biaya mengubah level yang tersentuh/ukuran lot), bukan kesalahan hitung.
- **Simulasikan variasi entry**: job latar belakang (progres + batal) yang menjalankan `run_backtest` pada potongan data: `baseline` (harus sama dengan trade asli), entry 1/2 candle lebih lambat, limit 0,25R/0,5R lebih baik. Peluang yang tidak terisi dicatat beserta PnL aslinya (pemenang terlewat / pecundang terhindar).
- API: `GET /api/runs/{id}/entry-exit[?stress=true]`, `POST /api/runs/{id}/entry-variants` atau job `entry-variants`.

## Rumus (penyebut)
| Metrik | Rumus | Penyebut |
|---|---|---|
| exit_efficiency | gerak terealisasi / MFE | MFE harga (> 0) |
| sl_usage | MAE / risiko awal | risiko awal |
| tp_reach | MFE / jarak entry-TP | jarak entry-TP |
| unrealized_r | (MFE − max(gerak, 0)) / risiko awal | risiko awal |
| entry_vs_signal_r | (harga isi − close candle sinyal) × arah / risiko awal | risiko awal |
| bruto → neto | bruto = Σ(pnl + costs_total); neto = bruto − spread − slippage − komisi − biaya swap | – |

## Batasan
Variasi hanya untuk trade asal market, ber-SL, exit `sl`/`tp` (level sama) atau `signal`/`end` (waktu sama); `trail`, `stop_out`, `resize`, parsial, pending: `unsupported` dan disebut. Lot asli dipakai. Entry lebih awal tidak disimulasikan (butuh informasi masa depan). Maksimal 300 trade pertama per simulasi (dapat diubah, `limited` ditampilkan). Hasil variasi adalah evidensi, bukan bukti perubahan strategi; uji terkontrol ada di bagian 05.

## Menonaktifkan
`DICKMOVE_DIAG_ENTRYEXIT=0` (endpoint 404, job gagal). Atau revert commit. Run tidak pernah diubah.

## Tes
`server/tests/test_entry_exit.py` (25), `web/tests/entryexit.test.tsx` (7).
