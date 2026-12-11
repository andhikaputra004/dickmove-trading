# Trading Research

Aplikasi riset trading lokal untuk satu pengguna: chart multi-timeframe, replay candle, drawing tools,
backtest, dan script indikator/strategi Python. Chart memakai [KLineChart](https://klinecharts.com) (Apache 2.0).

## Menjalankan

```sh
./setup.sh   # sekali saja (butuh python3 dan node)
./start.sh   # lalu buka http://127.0.0.1:8000
./test.sh    # semua pemeriksaan
```

Panduan instalasi lengkap (bahasa Inggris): [INSTALL.md](INSTALL.md).

Pengembangan dengan reload otomatis: `cd server && ../.venv/bin/python -m app`, dan di terminal lain `cd web && npm run dev`.

Data Anda disimpan di folder `data/` (tidak ikut git). Pindahkan dengan variabel `DATA_DIR`.

## Data

Tombol **Data** menerima CSV. Format ekspor MetaTrader tanpa header (`2004.06.11,05:18,O,H,L,C,volume`)
dan CSV berheader `time,open,high,low,close,volume` dikenali otomatis; kolom lain bisa dipetakan.
Pilih zona waktu sumber dengan benar. Impor file **M1**: semua timeframe disusun dari sana.

## Chart, replay, gambar

- Replay: tekan **Replay**, klik candle awal, lalu Play atau Step (`Shift + →`). "Langkah per M1/M5" membuat candle besar terbentuk bertahap.
- Gambar: pilih alat di kiri. Klik gambar untuk memilih; `Delete` menghapus, `Ctrl/Cmd+Z` membatalkan. Daftar gambar (tombol ≡) menampilkan, menyembunyikan, dan mengunci.
- Overlay bawaan KLineChart 10.1 yang dipakai: `segment`, `rayLine`, `straightLine`, `horizontalStraightLine`, `verticalStraightLine`, `priceChannelLine`, `fibonacciLine`, `brush`. Buatan sendiri: rectangle, posisi long/short, teks, ukur.

## Strategi (`strategies/*.py`)

```python
PARAMS = {"length": 20}          # bisa diubah dari UI; harus nilai literal

def on_bar(ctx):                 # dipanggil setiap candle tutup
    n = ctx.params["length"]
    if ctx.index < n:
        return
    if ctx.closes[-1] > ctx.highs[-n-1:-1].max() and ctx.position is None:
        ctx.buy(sl=ctx.lows[-n:].min())
    elif ctx.position and ctx.closes[-1] < ctx.closes[-n:].mean():
        ctx.close()
```

`ctx`: `times, opens, highs, lows, closes, volumes` (sampai candle ini saja), `position`, `equity`, `index`, `params`, `state`,
`buy(sl, tp)`, `sell(sl, tp)`, `close()`. Satu posisi pada satu waktu; order berlawanan membalik posisi.

Aturan simulasi: harga data dianggap **bid**; order market terisi di open candle berikutnya; SL/TP diperiksa pada data M1,
dan jika keduanya kena dalam satu bar M1 dianggap SL; gap melewati level terisi di open. Slippage tidak dikenakan pada TP.
Komisi dihitung per lot untuk satu trade penuh. Posisi yang masih terbuka ditutup di akhir rentang.

### Donchian breakout (`strategies/donchian.py`)

Trend following gaya Turtle: beli saat close menembus high `entry` candle sebelumnya (jual kebalikannya),
keluar saat menembus channel `exit` yang lebih pendek, stop sejauh `atr_stop` x ATR. Ini bukan jaminan profit;
bandingkan hasil di dua periode terpisah dan isi spread/slippage agar angkanya wajar.

### Claude: jam dan kalender (`strategies/claude_clock.py`)

Port strategi Claude dari kontes [Revelio-Trading/ai-trading-contest](https://github.com/Revelio-Trading/ai-trading-contest),
untuk M5: buy USDJPY 09:30-09:55 dan short 09:55-10:30 waktu Tokyo pada hari settlement (tanggal 5, 10, 15, 20, 25, 30),
dan short EURUSD 09:00-13:00 waktu London setiap hari kerja. Stop 0.5% / 1% dari close terakhir, saklar pengaman dari
hasil "di atas kertas" sinyal-sinyal lampau, ukuran posisi seperti kontes (`size_times`). Isi ukuran kontrak 100000,
spread 0.00001 (EURUSD) dan komisi 3.5. Satu simbol per backtest; laba/rugi USDJPY masih dalam yen (engine belum
mengonversi mata uang). Di pasangan lain `euro_short` hanya varian, bukan strategi aslinya.

### London Breakout dan Dual Thrust (`strategies/london_breakout.py`, `strategies/dual_thrust.py`)

Port dari [je-suis-tm/quant-trading](https://github.com/je-suis-tm/quant-trading), untuk M5. London Breakout:
breakout dari high/low jam 07:00-08:00 London dalam `window` menit pertama setelah 08:00, TP dan SL `chase_pct` / 2,
tutup 17:00 London. Dual Thrust: batas = open sesi 08:00 London ± k x range `days` sesi sebelumnya, bisa berbalik,
tutup 17:00 London. Dua kesalahan aslinya diperbaiki: range Dual Thrust tidak lagi ikut memakai hari itu sendiri,
dan batas London Breakout ditulis dalam persen harga. Risiko `risk` % per trade.

### Strategi harian dari awesome-claude-trading

Port dari [RitOnchain/awesome-claude-trading](https://github.com/RitOnchain/awesome-claude-trading) (folder
`strategies/` dan `code/`), untuk D1, satu aset per backtest, ukuran posisi berupa bobot (notional / equity):
`ts_momentum` (tanda return 12 bulan, bobot 10% / volatilitas, bulanan), `trend_filter` (di atas MA 210 hari ->
long, bulanan), `ma_trend` (di atas MA 50 hari -> long, bobot 40% / volatilitas), `vol_target` (selalu long, bobot
15% / volatilitas, maks 1.5x), `turn_of_month` (long hari terakhir bulan sampai hari ke-3), `halloween` (long
November-April), `weekly_reversal` (versi satu aset: tiap Jumat melawan arah minggu itu). Aslinya kebanyakan untuk
saham/portofolio banyak aset; strategi lintas aset dan fundamental tidak bisa diuji dengan data harga satu instrumen.
Isi modal yang cukup besar (mis. 100000) agar pembulatan 0.01 lot tidak mengubah bobot terlalu banyak.

### Smart Money V1 (`strategies/smc_sweep_bos.py`)

Liquidity sweep (ekor menembus high/low `lookback` candle lalu close kembali ke dalam), lalu Break of Structure
(close menembus pivot swing jangka pendek di sisi lain) dalam `bos_within` candle, lalu entry. Stop di luar ekor sweep
plus buffer (`buffer_atr` x ATR + `buffer_ticks` x `tick`). Mode A: tanpa TP, stop digeser per +1R (BE, +1R, +2R, ...).
Mode B: TP tetap +1R. Profil dipilih dari simbol (`profile` = `auto`); `direction`, `exit_mode`, `risk`, `session`
yang kosong/0 mengikuti profil.

| Profil | Timeframe | Arah | Keluar | Risiko | Sesi |
|---|---|---|---|---|---|
| XAUUSD | M5 | dua arah | A | 0.5% | - |
| BTCUSD | H1 | dua arah | A | 2% | - |
| US500, US100 | M15 | long saja | A | 1% | `ny` 09:30-16:00 New York |
| GBPUSD | M15 | dua arah | B | 1% | `london_ny` 08:00 London - 17:00 New York |

Timeframe dipilih di chart; laporan memberi peringatan bila tidak cocok dengan profil.

### Strategi: fungsi tambahan

`ctx.buy/sell(sl, tp, risk=None, target_r=None, weight=None)`: `risk` = risiko % untuk order ini (menggantikan
pengaturan panel), `target_r` = TP sejauh sekian R dari harga fill, `weight` = ukuran sebagai notional / equity
(1.0 = seluruh equity, memakai ukuran kontrak). Order ber-`weight` di sisi yang sama mengubah ukuran posisi bila lot-nya
berbeda: posisi ditutup (alasan `resize`) dan dibuka lagi di open berikutnya, jadi biayanya dihitung untuk seluruh posisi. `ctx.move_stop(harga)` menggeser stop posisi terbuka mulai candle
berikutnya; setiap geseran tercatat dan tampil di log serta saat replay. `ctx.warn(teks)` menampilkan catatan di laporan.
`ctx.symbol` dan `ctx.timeframe` tersedia.

### Latih/uji

Centang **Latih/uji 70/30**: rentang dibagi menurut jumlah candle, 70% awal (latih) dan 30% akhir (uji), masing-masing
mulai dari modal awal. Laporan menampilkan keduanya berdampingan: total return, CAGR, max drawdown, return/max DD,
win rate, profit factor, jumlah trade, dan return per tahun, plus log 10 trade pertama. Kalau hasil uji jauh lebih
buruk dari latih, strateginya kemungkinan overfit.

### Memutar simulasi

Setelah backtest selesai, tekan **Putar simulasi** (tombol **Semua data** menjalankan dari data pertama sampai
terakhir). Chart mulai di candle pertama rentang, lalu Play/Step memunculkan candle satu per satu beserta entry,
garis SL/TP, exit, saldo, equity, dan win rate sampai titik itu. **Trade berikutnya** melompat ke entry/exit
selanjutnya. Backtest dihitung sekali; simulasi hanya membuka hasilnya mengikuti waktu.

## Indikator (`indicators/*.py`)

```python
PARAMS = {"length": 14}
PANE = "sub"                     # "main" = di atas candle

def compute(data, params):       # data: DataFrame time, open, high, low, close, volume
    return {"mean": data["close"].rolling(params["length"]).mean()}
```

Dihitung pada candle yang sedang dimuat ditambah 1000 candle pemanasan. Saat replay, data dipotong di posisi replay.

## Batasan yang perlu diketahui

- **Script bukan sandbox keamanan.** Script berjalan di proses terpisah dengan timeout (`SCRIPT_TIMEOUT`, default 300 detik), tetapi punya akses penuh ke komputer Anda. Baca script orang lain sebelum menjalankannya.
- PnL mengasumsikan mata uang kuotasi sama dengan mata uang akun (USD untuk XAUUSD, GBPUSD, AUDUSD).
- Tidak ada simulasi margin: equity bisa minus tanpa margin call.
- Chart memuat histori mundur sampai titik gambar tertua, maksimal 50.000 candle. Gambar yang lebih tua dari itu bisa tampak bergeser dan terkunci sampai histori dimuat (geser chart ke kiri).
- Di timeframe besar, gambar menempel ke candle timeframe tersebut. Titik yang tidak berpindah candle tetap menyimpan waktu aslinya.
- Warna dan ketebalan berlaku untuk garis, bentuk, dan teks; kotak posisi long/short selalu merah/hijau.
- Risiko per trade hanya berlaku untuk order yang punya SL (`ma_cross`: isi `stop_distance`); selain itu dipakai lot tetap dan jumlahnya ditampilkan.
- Waktu di chart ditampilkan dalam UTC.
