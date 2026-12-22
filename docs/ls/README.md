# Indikator LS (6 Zona)

Alat bantu gambar, bukan sinyal.

## Pakai
1. Klik `+ LS atas` atau `+ LS bawah`.
2. Klik di chart pada candle dan level bahu kiri. Kotak muncul otomatis.
3. Geser garis untuk menghitung ulang, hapus lewat daftar gambar atau tombol Delete.

Logika: `server/app/ls.py`. Uji: `server/tests/test_ls.py`, `web/e2e/ls.spec.ts`.

## Beda dari handoff
- "Kandidat pertama" = yang **break-nya paling dulu**. Urutan menurut titik A (pseudocode bagian 5) membuat 56 dari 709
  kotak pada data acak berubah setelah tergambar (repaint; dihitung dengan aturan ekor asli handoff).
- **Ekor yang menembus titik A tidak membatalkan pengkolan** bila pullback-nya sudah terbentuk; kotak menunggu close.
  Handoff bagian 4 membatalkannya. Diubah setelah koreksi pada contoh H4 di bawah. Aturan lama: `wick_cancels: True`.
- Tidak ada timeframe MN (aplikasi berhenti di W1).
- Parameter bagian 9 ada di `ls.DEFAULTS`; belum bisa diatur dari layar.

## Contoh: low major H4
![Contoh H4](07-contoh-h4-major-low.png)

1. Garis `+ LS bawah` di low major H4 (1.11664, 9 Juni 2017).
2. Harga membuat low baru di bawahnya. Tanpa ini belum ada zona.
3. Harga naik lagi ke garis, berbelok turun, lalu close menembus puncak belokan itu: zona 1.11395 - 1.11779.

## Gaya RTM Zones
Pilih `Gaya: RTM Zones`. Main Kink = kotak LS utama; TTPK = semua pengkolan TF lebih kecil di dalamnya yang
**menyentuh garis bahu kiri** (keputusan pengguna), boleh bersarang. Garis dan zona hilang di timeframe di atas TF asal. Lookback dihitung dalam candle TF
asal, mundur dari candle terbaru, dan tidak pernah lebih awal dari ujung kiri garis.

Dokumen RTM tidak memuat aturan OHLC, jadi aturan Main Kink dan TTPK di sini adalah pilihan kita, bukan salinan produknya.
Merah = atas, biru = bawah, dan zona yang ditembus jadi abu-abu juga pilihan kita.

![TTPK menyentuh garis](08-ttpk-menyentuh-garis.png)
![TTPK di contoh Juni 2017](09-ttpk-contoh-juni-2017.png)

Sumber (readthemarket.com, halaman `what-is-rtm` dan `rtm-zones-indicator`):
- LS = garis; LS Kink = "the shape that crosses that line after it broke".
- TTPK = "to the pip kink": gambar resminya menulis "it will draw your main kink, and all to the pip kinks your history
  holds". Di gambar itu semua pita melintasi garis, bersarang, dan ada 8 buah untuk satu garis.
- Tidak dijelaskan: batas tebal TTPK, dihitung dari ekor atau close, dan kapan TTPK batal.

Di contoh Juni 2017 TTPK tertipis terbentuk setelah ekor 23 Juni menembus Main Kink. Apakah itu sah belum diputuskan.

![Garis H4 dilihat di H1](04-rtm-h1.png)
![Garis H4 tersembunyi di D1](05-rtm-d1-tersembunyi.png)

## Candle panjang
Kalau satu candle TF asal menembus garis (open dan close di sisi berbeda) dan panjangnya minimal 2x rata-rata 14 candle
sebelumnya, zona = pengkolan yang **ditembus** candle itu, dicari di TF lebih kecil mulai dari yang terbesar sampai M1.
Pengkolannya boleh mulai sebelum candle panjang. Ia didahulukan daripada pengkolan yang baru terbentuk sesudahnya.
Angka 2x dan 14 adalah pilihan kita, bukan dari Daud atau RTM.

Contoh koreksi pengguna, EURUSD D1, garis 1.16692: zona 1.16376 - 1.16780 (H4, 10-14 November 2017). Tanpa aturan ini
hasilnya 1.17177 - 1.19404 (D1), yang tidak menyentuh garis.

![Candle panjang di D1](10-candle-panjang-d1.png)
![Zona yang sama di H1](11-candle-panjang-h1.png)

## Backtest (`strategies/ls_entry.py`)
Aturan entry, SL dan TP adalah asumsi, bukan materi Daud; bahu kiri diganti swing otomatis (5 candle kiri-kanan).

EURUSD H1, 2017-04-19 s.d. 2018-02-07 (contoh data paket Python `backtesting`), spread 0.8 pip, risiko 1%, modal 10.000:

| Target | Arah | Trade | Win | PF | Return | Max DD |
|---|---|---|---|---|---|---|
| 1R | dua arah | 114 | 43.9% | 0.78 | -13.4% | 13.9% |
| 2R | dua arah | 97 | 32.0% | 0.89 | -7.2% | 16.1% |
| 3R | dua arah | 82 | 20.7% | 0.73 | -16.6% | 18.6% |
| 2R | sell (LS atas) | 61 | 24.6% | 0.58 | -18.6% | 19.9% |
| 2R | buy (LS bawah) | 57 | 45.6% | 1.72 | +24.8% | 4.6% |

Dua arah digabung rugi di semua target. Dengan aturan ekor lama hasil 2R dua arah +3.6% (88 trade). Baris buy bagus di periode saat EURUSD sedang naik, jadi jangan
dianggap bukti. Belum diuji di XAUUSD, dan belum dibandingkan dengan tanda manual (uji nomor 9).

![Indikator](01-indikator-ls.png)
![LS ignored](02-ls-ignored.png)
![Backtest](03-backtest-ls.png)
