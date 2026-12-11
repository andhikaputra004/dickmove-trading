# Strategi Donchian breakout + simulasi backtest yang bisa diputar di chart

## Context

Kamu ingin satu metode quant di web ini, dan melihat backtest berjalan dari data awal sampai akhir, candle demi candle.

Temuan:
- `awesome-quant` adalah daftar library/tool. Tidak ada strategi dengan performa terverifikasi di sana, jadi tidak ada "metode paling high perform" yang bisa diambil.
- Web kamu sudah punya mesin backtest (`server/app/backtest.py`, strategi = 1 file di `strategies/`) dan replay candle (`web/src/replay.ts`), tetapi keduanya terpisah.

Pilihanmu: **mesin sendiri + Donchian breakout (gaya Turtle)**, ditampilkan sebagai **animasi di chart**.
Donchian dipilih karena sudah lama terdokumentasi, bukan karena terbukti paling untung. Hasil di datamu bisa saja rugi.

## Pendekatan yang dipertimbangkan

| Pendekatan | Untung | Rugi |
|---|---|---|
| **Mesin sendiri + Donchian (dipilih)** | Tanpa library baru, aturan fill konservatif tetap | Indikator ditulis sendiri |
| Library backtrader | Banyak indikator bawaan | Dependency + adapter, aturan fill berbeda |
| ML (Qlib/FinRL) | Paling "quant" | Berat, training, mudah overfit |

## Desain

Alur: Backtest → pilih `donchian` → (tombol **Semua data**) → Jalankan → **Putar simulasi** → chart mulai di candle pertama rentang, candle muncul satu per satu.

```
[Play] [Step] [10×/detik] [Trade berikutnya]  2015-03-02 14:00 UTC  [Keluar]
┌ Saldo 10.420 · Equity 10.515 · Trade 12 · Win 41,7% · LONG 0.10 @1201.50 SL 1190.20 (+95,00) ┐
│  chart: ▲ entry, garis entry/SL/TP selama posisi terbuka, ● exit + PnL setelah tutup        │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
```

Backtest tetap dihitung sekali di server. Simulasi hanya membuka hasilnya mengikuti posisi replay, sehingga angkanya sama persis dengan laporan, dan exit/PnL masa depan tidak tampil sebelum waktunya.

## Perubahan

1. **`strategies/donchian.py`** (baru), pola seperti `strategies/ma_cross.py`.
   - `PARAMS = {"entry": 20, "exit": 10, "atr": 20, "atr_stop": 2.0, "allow_short": True}`
   - Long: close > high tertinggi `entry` candle sebelumnya, SL = close − `atr_stop`×ATR. Short kebalikannya.
   - Exit long: close < low terendah `exit` candle sebelumnya (`ctx.close()`). Breakout berlawanan membalik posisi (atau hanya menutup bila `allow_short` false).
   - ATR = rata-rata true range `atr` candle. Penyimpangan dari Turtle asli: sinyal saat candle tutup, tanpa pyramiding.
2. **`server/app/worker.py`**: hasil backtest diberi `last` (waktu bar dasar terakhir dalam rentang) sebagai titik henti simulasi. Run lama tanpa `last` berjalan sampai akhir data.
3. **`web/src/simulation.ts`** (baru): fungsi murni `snapshot(run, cursor, price)` → saldo, equity, jumlah trade, win rate, posisi terbuka + floating PnL (short memakai spread, sama seperti `Broker.unrealized`).
4. **`web/src/replay.ts`**: `ReplayController` mendapat `limit` opsional: pause dan `atEnd` saat cursor mencapainya.
5. **`web/src/App.tsx`**: mode simulasi.
   - Mengikuti dataset/timeframe/day milik run (pola `jumpTo`), lalu memakai ulang `startReplay`/`ReplayController`. Permintaan mulai diproses di `load()` supaya tidak dibatalkan efek `replay.exit()` saat dataset berganti.
   - HUD statistik, tombol **Trade berikutnya** (lompat ke entry/exit berikutnya), kecepatan tambahan 25× dan 50× (kecepatan nyata dibatasi lama request).
   - Keluar replay, ganti dataset, atau memilih run lain mengakhiri simulasi.
6. **`web/src/chart.ts` + `web/src/overlays.ts`**: `renderTrades` menggambar overlay baru `openTrade` (entry, SL, TP) untuk trade dengan `entry_time <= cursor < exit_time`. Mark trade selesai memakai `tradeMark` yang sudah ada.
7. **`web/src/BacktestPanel.tsx`**: tombol **Putar simulasi** pada hasil, tombol **Semua data** untuk rentang.
8. **`web/src/api.ts`**: tipe `Trade` ditambah `sl`, `tp`; `Run` ditambah `last?`.
9. **`README.md`**: bagian singkat tentang Donchian dan simulasi. Salinan desain ini ke `docs/superpowers/specs/2026-12-05-donchian-simulasi-design.md`.

Di luar cakupan: optimizer parameter, library baru, auto-pause tiap trade, trading live.

## Urutan kerja (test dulu)

1. Test Donchian di `server/tests/test_samples.py` dengan parameter kecil dan data buatan (`flat`, `load`, `run` dari `backtest_helpers`) → strategi.
2. Test `last` → `worker.py`.
3. Vitest `web/tests/simulation.test.ts` (sebelum entry, posisi terbuka, sesudah exit, short + spread) dan test `limit` di `web/tests/replay.test.ts` → implementasi.
4. UI: App, chart, overlay, panel.
5. E2E di `web/e2e/app.spec.ts`: jalankan backtest → Putar simulasi → Step → HUD tampil, candle terakhir di chart = cursor.

## Verifikasi

- `./test.sh` (pytest, typecheck, vitest, build, playwright). Jalankan `./setup.sh` dulu bila `.venv` belum ada di worktree ini.
- Manual: `./start.sh`, impor CSV XAUUSD (atau arahkan `DATA_DIR` ke data yang sudah ada), jalankan `donchian` H1/H4 semua data dengan spread dan slippage terisi, putar simulasi, cocokkan saldo akhir HUD dengan Net profit laporan.
- Laporkan angka apa adanya (net, profit factor, drawdown). Untuk menilai overfit, bandingkan dua periode terpisah.
