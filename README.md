# Trading Research

Aplikasi riset trading lokal untuk satu pengguna: chart multi-timeframe, replay candle, drawing tools,
backtest, dan script indikator/strategi Python. Chart memakai [KLineChart](https://klinecharts.com) (Apache 2.0).

## Menjalankan

```sh
./setup.sh   # sekali saja (butuh python3 dan node)
./start.sh   # lalu buka http://127.0.0.1:8000
./test.sh    # semua pemeriksaan
```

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
