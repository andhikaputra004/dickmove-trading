# Diagnosis 02: tab Diagnosis

Tab baru "Diagnosis" di hasil Backtest mengelompokkan transaksi satu run menurut kondisi yang diketahui saat entry.

## Pakai
1. Jalankan backtest (run harus dibuat setelah fitur capture, lihat `01-capture.md`).
2. Buka tab **Diagnosis**. Tiap dimensi punya tabel: jumlah trade, R bersih rata-rata, profit factor, win rate, PnL.
3. Cari kelompok dengan R bersih negatif dan jumlah trade cukup. Tanda **sampel kecil** (< 10 trade) berarti angkanya belum bisa dipercaya; **tumpang tindih** berarti lebih dari satu sesi aktif.
4. **Lihat trade** membuka daftar trade kelompok itu; klik baris untuk lompat ke chart.
5. API: `GET /api/runs/{id}/diagnosis?htf=D1&min_sample=10`; CSV: `GET /api/runs/{id}/diagnosis.csv` (isi sama dengan JSON).

## Dimensi dan rumus
Semua diturunkan hanya dari bar M1 sebelum bar entry, dan candle (timeframe strategi atau HTF) yang sudah tutup penuh.
| Dimensi | Aturan |
|---|---|
| session | Asia (Tokyo 09–18), London (08–17), New York (08–17), jam lokal + DST, awal termasuk, akhir tidak. Kelompok = himpunan sesi aktif (`london+newyork`, …) atau `off` |
| weekday | Hari dagang menurut batas hari run (NY 17:00): Minggu malam = Senin |
| hour | Jam lokal 0–23 di zona batas hari |
| direction | long / short |
| regime | Efficiency Ratio 20 candle ≥ 0,30 = trend, selain itu range; < 21 candle = unknown |
| volatility | Persentil ATR(14) terhadap 100 ATR terakhir: < 33,3 low, ≥ 66,7 high, sisanya mid; riwayat kurang = unknown |
| htf_trend | tanda (close − SMA20) candle D1 (W1 bila timeframe ≥ D1) terakhir yang tertutup, dibanding arah trade: aligned / counter / unknown |

`avg_r` = rata-rata `pnl / risk_money` (R bersih; hanya trade dengan SL). Rekonsiliasi: tiap dimensi eksklusif, Σ jumlah dan Σ PnL sama dengan total; selisih tampil di respons (`reconciliation`).

## Batasan
- Run lama (sebelum capture) dijawab 409: jalankan ulang.
- Dataset harus sama dengan saat run; waktu entry diverifikasi, bila beda → 409.
- Statistik kelompok bukan bukti sebab-akibat; tidak ada uji signifikansi di sini.
- Ambang adalah default terdokumentasi, bukan hasil optimasi.

## Menonaktifkan
`DICKMOVE_DIAG_TAB=0`: endpoint 404 dan tab menampilkan pesan. Hasil run tidak berubah.

## Tes
`server/tests/test_diagnosis.py` (25), `web/tests/diagnosis.test.tsx` (6).
