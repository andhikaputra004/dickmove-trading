# Handoff v2: Indikator LS (6 Zona) + gaya RTM Zones

Tanggal: 23 Desember 2026. Menggantikan `HANDOFF_LS_6Zona.md` (22 Desember 2026).

Dokumen ini berdiri sendiri: logika, kode acuan, dan data uji ada di dalamnya, jadi indikatornya bisa dibangun ulang di
platform mana pun (MT5, TradingView, aplikasi lain) tanpa membuka repo.

## 1. Tujuan dan batas

Alat **bantu gambar**, bukan sinyal. Pengguna menaruh garis datar di **bahu kiri**; indikator menggambar zona **LS**
(pengkolan di garis itu) dan pengkolan kecil di dalamnya.

Aturan kerja yang tetap berlaku:

- Jangan membongkar file EX4/EX5 produk RTM Zones. Kode kita ditulis sendiri dari perilaku yang dijelaskan terbuka.
- Jangan mengarang aturan trading. Materi tidak memuat aturan rinci entry, SL, dan TP.
- Jangan menebak kepanjangan "LS".
- Bahu kiri sengaja **tidak** dideteksi otomatis. Penilaiannya milik pengguna.

## 2. Status

| Bagian | Status |
|---|---|
| Logika + tampilan di aplikasi web repo ini | Selesai |
| Uji logika (`server/tests/test_ls.py`) | 23 lolos |
| Dicocokkan dengan koreksi pengguna | 3 contoh EURUSD cocok (bagian 9) |
| Uji 20 LS yang ditandai manual | **BELUM** |
| XAUUSD dan data M1 asli | **BELUM** (menunggu CSV pengguna) |
| Versi MT5 / TradingView dengan aturan v2 | **BELUM** (`LS_6Zona.mq5` lama memakai aturan v1) |
| Backtest entry | Belum menunjukkan keunggulan (bagian 10) |

## 3. Yang berubah dari v1

| Hal | v1 | v2 | Alasan |
|---|---|---|---|
| Kandidat "pertama" | Titik A paling awal | **Break** paling awal | Versi A membuat kotak yang sudah tergambar bisa berganti (repaint) |
| Ekor menembus A tanpa close | Selalu membatalkan | Membatalkan hanya selama pullback belum ada | Koreksi pengguna, contoh Juni 2017 |
| Jarak puncak | 0.5 x H | **0.25 x H** | Koreksi pengguna, contoh September 2017 |
| Candle panjang | Tidak ada | Zona dicari di TF kecil sampai M1 (bagian 6) | Koreksi pengguna, contoh November 2017 |
| Gaya RTM Zones + TTPK | Tidak ada | Ada (bagian 7) | Permintaan pengguna |
| Timeframe terbesar | MN | W1 | Batas aplikasi ini; di platform lain MN boleh dipakai |

## 4. Istilah

| Istilah | Arti di sini |
|---|---|
| Bahu kiri | Swing di sisi kiri struktur; levelnya ditarik garis datar ke kanan |
| Pengkolan | Belokan harga berbentuk N: turun, pullback, turun lagi (atau kebalikannya) |
| LS / Main Kink | Pengkolan utama di garis bahu kiri. "Main Kink" adalah namanya di gaya RTM |
| TTPK | "To the pip kink": pengkolan TF lebih kecil di dalam Main Kink yang **menyentuh garis** |
| Ignored | Zona yang sudah ditembus close; tetap digambar |
| H | Tinggi zona, `B - A` |

## 5. Logika inti (LS atas)

Masukan: garis (level **L**, waktu ujung kiri, arah, TF asal) dan candle yang **sudah tutup**.

```
        puncak flag
           /\
bahu kiri /  \
   /\----/----\--/B\-------- L
  /  \  /      \/   \
 /    \/       A     \  <- close di bawah A = zona sah
```

1. **Puncak** = high tertinggi sejak ujung kiri garis sampai candle A.
2. **A** = low sebuah candle yang lebih rendah dari low candle sebelumnya.
3. **B** = high tertinggi pullback setelah A. B harus lebih tinggi dari high candle A.
4. **Break** = candle pertama yang close di bawah A, paling cepat dua candle setelah A dan paling lambat 50 candle.
   Sebelum break tidak ada yang digambar.
5. **Zona** = dari A sampai B (memakai ekor), mulai dari waktu A, diperpanjang ke kanan.

Kandidat gugur bila:

- ekor menembus A **sebelum** pullback ada (A masih bergerak);
- B mencapai puncak;
- garis terlalu jauh: harus `A - 0.25*H <= L <= B + 0.25*H`;
- puncak terlalu dekat: harus `puncak >= B + 0.25*H`.

Pilih kandidat yang **break-nya paling dulu**; bila sama, A yang paling awal.

**LS bawah** = cerminan. Balik tanda harga, tukar high dan low, pakai fungsi yang sama, lalu balik hasilnya.

### Kode acuan

Python murni, tanpa pustaka. Hasilnya sudah dibandingkan dengan kode asli di repo (bagian 9).

```python
def cari(bar, L, dalam=None, jendela=None, semua=False, tol=0.25, jarak=0.25, maks=50):
    """LS atas. bar = daftar (high, low, close) dari candle di ujung kiri garis.
    Kembali (A, B, indeks A, indeks break) atau None; daftar kotak bila semua=True.
    dalam   = (indeks pertama, indeks break terakhir, batas atas, batas bawah): cari pengkolan kecil.
    jendela = (indeks awal, indeks akhir): break harus jatuh di sini (candle panjang)."""
    n, puncak, hasil = len(bar), float("-inf"), []
    akhir = dalam[1] if dalam else jendela[1] if jendela else n - 1
    for i in range(n):
        tinggi, A, _ = bar[i]
        puncak = max(puncak, tinggi)
        if i == 0 or (dalam and i < dalam[0]) or bar[i - 1][1] <= A:
            continue
        B, tembus = float("-inf"), None
        for k in range(i + 1, min(akhir, n - 1, i + maks) + 1):
            high, low, close = bar[k]
            if close < A:
                tembus = k
                break
            if low < A and B <= tinggi:      # pullback belum ada
                break
            B = max(B, high)
            if B >= puncak:
                break
        if tembus is None or tembus < i + 2 or B <= tinggi:
            continue
        if jendela and tembus < jendela[0]:
            continue
        H, t = B - A, 0 if dalam else tol    # pengkolan kecil: garis harus melewati kotak
        if not A - t * H <= L <= B + t * H or puncak < B + jarak * H:
            continue
        if dalam and (B > dalam[2] or A < dalam[3] or H >= dalam[2] - dalam[3]):
            continue
        hasil.append((A, B, i, tembus))
    if semua:
        return hasil
    if dalam:                                # pengkolan kecil: yang paling tipis
        return min(hasil, key=lambda x: (x[1] - x[0], x[2]), default=None)
    return min(hasil, key=lambda x: (x[3], x[2]), default=None)


def cari_bawah(bar, L):
    x = cari([(-low, -high, -close) for high, low, close in bar], -L)
    return x and (-x[1], -x[0], x[2], x[3])  # (bawah, atas, indeks awal, indeks break)
```

Versi yang lebih cepat boleh berhenti memindai begitu tidak ada lagi A yang bisa break lebih dulu.

## 6. Multi-timeframe

Urutan TF: W1, D1, H4, H1, M30, M15, M5, M1. Hanya TF asal garis ke bawah, dan tidak lebih kecil dari data yang ada.
Batas hari di aplikasi ini 17:00 New York; di MT5 ikut waktu server broker, jadi zona H4 dan D1 bisa sedikit berbeda.

### 6.1 Zona utama

1. Cari di TF asal. Bila tidak ada, turun satu TF sampai M1. Pindai maksimal 20.000 candle per TF.
2. Cek **candle panjang** (6.2). Bila memberi zona, zona itu yang dipakai.
3. Bila keduanya kosong, tampilkan "belum ada pengkolan di garis ini".

### 6.2 Candle panjang

Satu candle besar bisa menyembunyikan pengkolan yang hanya tampak di TF kecil. Untuk LS atas, candle TF asal disebut
panjang bila:

- open di atas garis dan close di bawahnya (LS bawah: sebaliknya), **dan**
- `high - low` minimal **2 x** rata-rata `high - low` dari 14 candle sebelumnya.

Untuk tiap candle panjang, urut waktu:

1. Bila candle itu selesai **setelah** zona dari 6.1 langkah 1 mulai, berhenti. Zona langkah 1 yang dipakai.
2. Cari di TF di bawah TF asal, dari yang terbesar sampai M1, pengkolan yang **break-nya terjadi di dalam** candle itu
   (parameter `jendela`). Pengkolannya boleh mulai sebelum candle panjang, tetapi tidak sebelum ujung kiri garis.
3. TF pertama yang memberi hasil dipakai.

### 6.3 Pengkolan kecil (gaya 6 Zona)

Untuk tiap TF di bawah TF zona utama, cari di rentang waktu A sampai candle break zona utama selesai (parameter `dalam`):

- garis harus melewati kotak (toleransi 0);
- di dalam kotak sebelumnya dan lebih kecil;
- ambil yang paling tipis di TF itu, lalu pakai sebagai batas untuk TF berikutnya.

## 7. Gaya RTM Zones

Zona utamanya sama. Bedanya di pengkolan kecil dan tampilan.

- **TTPK** = **semua** pengkolan di TF lebih kecil, di dalam Main Kink, yang melewati garis (`dalam` + `semua=True`, batasnya
  selalu Main Kink). Boleh bersarang. Harga yang sama persis di dua TF cukup digambar sekali, pakai TF yang lebih besar.
  Urutkan dari paling lebar ke paling tipis.
- **Lookback** = hanya baca N candle terakhir TF asal, tidak pernah lebih awal dari ujung kiri garis.
- Garis dan zona disembunyikan di TF yang lebih besar dari TF asal.

Dasarnya:

- Keputusan pengguna: "TTPK harus menyentuh garis bahu kiri".
- readthemarket.com (`what-is-rtm`, `rtm-zones-indicator`): LS Kink = "the shape that crosses that line after it broke";
  TTPK = "all to the pip kinks your history holds". Gambar resminya memuat 8 TTPK bersarang untuk satu garis.
- Situs itu **tidak** menjelaskan batas tebal TTPK, ekor atau close, dan kapan TTPK batal.

## 8. Status, tampilan, dan interaksi

Status dihitung dari candle tertutup setelah break, di TF tempat zona utama ditemukan (contoh LS atas):

| Status | Syarat | Tampilan |
|---|---|---|
| Belum disentuh | Harga belum pergi lalu kembali | Kotak berwarna |
| Sudah disentuh | Satu candle utuh di bawah zona, lalu high kembali masuk | Label ditambah "sudah disentuh" |
| Ignored | Ada close di atas zona | Abu-abu putus-putus, tetap diperpanjang |

Ignored didahulukan bila dua syarat terpenuhi.

| Elemen | 6 Zona | RTM Zones |
|---|---|---|
| Warna LS atas / bawah | `#ef5350` / `#26a69a` | `#ef5350` / `#2962ff` |
| Pengkolan kecil | Warna sama | `#ffb300` |
| Garis tepi zona utama | 1 px | 3 px |
| Label | `LS atas H4` | `Main Kink H4 · 6 TTPK` |
| Pilihan tampilan | Semua / utama + terkecil / utama saja | Sama |
| Kotak kecil tampil di | TF asalnya ke bawah | TF garis ke bawah |

Interaksi: tombol `+ LS atas` dan `+ LS bawah`, lalu klik di bahu kiri. Garis selalu datar dan bisa digeser; zona dihitung
ulang. Hapus garis berarti zonanya hilang. Garis disimpan, zona tidak (selalu dihitung ulang).

## 9. Uji yang harus lolos

1. LS bawah dari harga yang dicerminkan = cerminan persis LS atas.
2. **Tidak repaint:** data yang dipotong tepat di candle break memberi zona yang sama dengan data penuh.
3. Data acak: semua zona memenuhi syarat bagian 5.
4. Sebelum ada close yang menembus A, tidak ada zona.
5. Candle yang belum tutup tidak dipakai.
6. Pengkolan kecil selalu di dalam zona dan lebih kecil. TTPK selalu melewati garis.
7. Pergi lalu kembali = "sudah disentuh". Close melewati zona = "ignored".
8. Tiga contoh asli di Lampiran A.

| Contoh | Garis | TF asal | Zona yang benar |
|---|---|---|---|
| Juni 2017 | 1.11664, LS bawah | H4 | 1.11395 - 1.11779 (H4) |
| September 2017 | 1.19108, LS atas | D1 | 1.18373 - 1.20353 (D1) |
| November 2017 | 1.16692, LS bawah | D1 | 1.16376 - 1.16780 (H4, lewat candle panjang) |

**Uji terpenting, belum dilakukan:** tandai manual 20 LS di chart asli, bandingkan dengan indikator, catat yang beda.

Kode acuan bagian 5 dibandingkan dengan `server/app/ls.py` pada 52.888 data acak,
dalam 5 mode (LS atas, LS bawah, candle panjang, pengkolan kecil, TTPK): **0 perbedaan**. Contoh Juni dan September juga cocok.
Contoh November diuji lewat `server/tests/test_ls.py`, karena butuh aturan bagian 6.

## 10. Backtest (hanya percobaan)

Entry, SL, dan TP di sini **asumsi**, bukan materi: limit di tepi zona, SL di seberang zona + 10% H, bahu kiri diganti
swing otomatis 5 candle. EURUSD H1, 19 April 2017 - 7 Februari 2018, spread 0.8 pip, risiko 1%, modal 10.000.

| Target | Arah | Trade | Win | PF | Return | Max DD |
|---|---|---|---|---|---|---|
| 1R | dua arah | 126 | 49.2% | 0.96 | -2.7% | 14.5% |
| 2R | dua arah | 102 | 34.3% | 0.98 | -1.3% | 18.5% |
| 3R | dua arah | 84 | 20.2% | 0.69 | -18.4% | 24.3% |
| 2R | sell | 73 | 28.8% | 0.71 | -14.6% | 17.7% |
| 2R | buy | 61 | 47.5% | 1.89 | +31.1% | 4.3% |

Dua arah rugi di semua target. Buy bagus karena EURUSD sedang naik di periode itu; jangan dianggap bukti.

## 11. Parameter: pilihan kita, bukan aturan Daud atau RTM

| Parameter | Nilai | Nama di `ls.DEFAULTS` |
|---|---|---|
| Break memakai | close | `break_on` |
| Candle kiri untuk A | 1 | `left` |
| Panjang maksimal pengkolan | 50 candle | `max_len` |
| Toleransi garis (zona utama) | 0.25 x H | `tolerance` |
| Jarak puncak | 0.25 x H | `peak` |
| Maksimal pindai per TF | 20.000 candle | `max_scan` |
| Candle panjang | 2 x rata-rata | `long` |
| Rata-rata dari | 14 candle | `average` |
| Ekor selalu membatalkan (aturan v1) | tidak | `wick_cancels` |

Di aplikasi web, parameter ini belum bisa diubah dari layar.

## 12. Yang belum diputuskan atau belum ada

1. **Haruskah zona utama menyentuh garis juga?** Dengan toleransi 0.25 x H, hanya 32 dari 100 garis contoh H4 yang zonanya
   benar-benar menyentuh garis. Sumber RTM menyebut "crosses that line". Dengan toleransi 0, ketiga contoh di atas tidak
   berubah. Usul: ya. **Menunggu jawaban pengguna.**
2. TTPK yang terbentuk setelah ekor menembus Main Kink (ada di contoh Juni 2017): sah atau tidak?
3. Setelah ignored, indikator belum mencari pengkolan baru saat harga kembali.
4. SRSD, CP, dan CP ignored belum ada. Banyaknya pengkolan kecil **bukan** CP.
5. Alert belum ada.

## 13. Lokasi di repo

Branch `claude/focused-cerf-c47dpw`.

| Isi | File |
|---|---|
| Logika | `server/app/ls.py` (`analyze` = pintu masuk) |
| API | `POST /api/datasets/{id}/ls` di `server/app/main.py` |
| Tampilan | `web/src/ls.ts`, `web/src/useLs.ts`, `web/src/overlays.ts` (`lsLine`, `lsBox`) |
| Uji | `server/tests/test_ls.py`, `web/e2e/ls.spec.ts` |
| Backtest | `strategies/ls_entry.py` |
| Gambar dan catatan | `docs/ls/` |

Jalankan: `./setup.sh` sekali, lalu `./start.sh`, buka <http://127.0.0.1:8000>.

## 14. Langkah berikutnya

1. Jawab pertanyaan 1 di bagian 12.
2. Pasang data XAUUSD, termasuk M1, lalu uji candle panjang dan TTPK di data asli.
3. Lakukan uji 20 LS manual, lalu setel parameter bagian 11 dari hasilnya.
4. Untuk MT5 atau TradingView: buat bagian 5 sampai 7 sebagai fungsi murni, lolos Lampiran A, baru buat tampilannya.
   Di TradingView, data TF kecil untuk riwayat lama terbatas, jadi TTPK dan candle panjang mungkin tidak lengkap.

### Prompt pembuka untuk Claude Code

> Baca HANDOFF_LS_6Zona_v2.md. Cek struktur project ini dan platformnya, lalu usulkan tempat fitur LS. Buat logika bagian 5
> sampai 7 sebagai fungsi murni dan loloskan uji bagian 9 beserta Lampiran A sebelum membuat tampilan. Jangan menambah
> aturan trading yang tidak ada di dokumen, dan tanyakan dulu hal di bagian 12 kalau memengaruhi hasil.

## Lampiran A: candle asli untuk uji

EURUSD, dari data contoh paket Python `backtesting`. Candle pertama = candle di ujung kiri garis.

**Juni 2017**, H4, `(high, low, close)`. `cari_bawah(JUNI, 1.11664)` harus memberi 1.11395 - 1.11779.

```python
JUNI = [
    (1.11998, 1.11664, 1.11969), (1.11586, 1.11451, 1.11556), (1.11536, 1.11191, 1.11246),
    (1.11690, 1.11448, 1.11684), (1.11712, 1.11604, 1.11632), (1.11717, 1.11624, 1.11710),
    (1.11779, 1.11546, 1.11681), (1.11744, 1.11570, 1.11610), (1.11641, 1.11454, 1.11556),
    (1.11575, 1.11395, 1.11513), (1.11536, 1.11454, 1.11495), (1.11640, 1.11470, 1.11617),
    (1.11879, 1.11619, 1.11716), (1.11802, 1.11618, 1.11761), (1.12088, 1.11752, 1.11971),
]
```

**September 2017**, D1, `(high, low, close)`. `cari(SEPTEMBER, 1.19108)` harus memberi 1.18373 - 1.20353.

```python
SEPTEMBER = [
    (1.19108, 1.17942, 1.18558), (1.18932, 1.18306, 1.18691), (1.18896, 1.17284, 1.17734),
    (1.18142, 1.17717, 1.17950), (1.18242, 1.17154, 1.17529), (1.17642, 1.16888, 1.17590),
    (1.17850, 1.17042, 1.17726), (1.18476, 1.17484, 1.18219), (1.18384, 1.17700, 1.17804),
    (1.17928, 1.16873, 1.17350), (1.17790, 1.16813, 1.17676), (1.17902, 1.16622, 1.17242),
    (1.17749, 1.17087, 1.17607), (1.18280, 1.17314, 1.18146), (1.18244, 1.17454, 1.17615),
    (1.18232, 1.17402, 1.18071), (1.18182, 1.17842, 1.18002), (1.19415, 1.17736, 1.19232),
    (1.19839, 1.19171, 1.19786), (1.20705, 1.19461, 1.19718), (1.19845, 1.18810, 1.18842),
    (1.19126, 1.18232, 1.19090), (1.19800, 1.18498, 1.18598), (1.19224, 1.18737, 1.18961),
    (1.19410, 1.18684, 1.19150), (1.19504, 1.19032, 1.19177), (1.20594, 1.19144, 1.20241),
    (1.20928, 1.20150, 1.20353), (1.20297, 1.19480, 1.19538), (1.19782, 1.19264, 1.19666),
    (1.19951, 1.18728, 1.18856), (1.19226, 1.18373, 1.19182), (1.19877, 1.19008, 1.19476),
    (1.19692, 1.19152, 1.19546), (1.20067, 1.19497, 1.19946), (1.20353, 1.18616, 1.18932),
    (1.19538, 1.18660, 1.19420), (1.20044, 1.19366, 1.19478), (1.19363, 1.18318, 1.18480),
    (1.18616, 1.17573, 1.17935), (1.17955, 1.17170, 1.17451),
]
```

**November 2017**, H4, `(jam, open, high, low, close)`. Jam dihitung dari 7 November 2017 22:00 UTC. Garis 1.16692, LS bawah,
TF asal D1 (hari mulai 22:00 UTC). Enam baris terakhir disederhanakan: satu candle mewakili satu hari, untuk meniru pengkolan
D1 yang terbentuk belakangan. Hasil lengkap (bagian 6) harus 1.16376 - 1.16780 dari H4.

```python
NOVEMBER = [
    (0, 1.15888, 1.16065, 1.15862, 1.15961), (4, 1.15958, 1.16005, 1.15936, 1.15962),
    (8, 1.15962, 1.16114, 1.15852, 1.15922), (12, 1.15918, 1.16069, 1.15836, 1.15912),
    (16, 1.15910, 1.16039, 1.15790, 1.15934), (20, 1.15934, 1.15990, 1.15894, 1.15944),
    (24, 1.15959, 1.15977, 1.15856, 1.15938), (28, 1.15938, 1.16052, 1.15910, 1.16032),
    (32, 1.16032, 1.16158, 1.15896, 1.16022), (36, 1.16020, 1.16445, 1.15991, 1.16044),
    (40, 1.16042, 1.16550, 1.16005, 1.16404), (44, 1.16406, 1.16500, 1.16378, 1.16416),
    (48, 1.16384, 1.16545, 1.16384, 1.16460), (52, 1.16458, 1.16496, 1.16412, 1.16458),
    (56, 1.16458, 1.16622, 1.16228, 1.16604), (60, 1.16599, 1.16599, 1.16384, 1.16483),
    (64, 1.16488, 1.16780, 1.16484, 1.16590), (68, 1.16593, 1.16692, 1.16580, 1.16650),
    (120, 1.16585, 1.16657, 1.16448, 1.16503), (124, 1.16500, 1.16604, 1.16490, 1.16584),
    (128, 1.16584, 1.16586, 1.16376, 1.16411), (132, 1.16412, 1.16754, 1.16382, 1.16702),
    (136, 1.16706, 1.16742, 1.16549, 1.16628), (140, 1.16625, 1.16711, 1.16618, 1.16670),
    (144, 1.16685, 1.16764, 1.16614, 1.16703), (148, 1.16702, 1.16766, 1.16664, 1.16739),
    (152, 1.16738, 1.17200, 1.16646, 1.17179), (156, 1.17177, 1.17640, 1.17129, 1.17518),
    (160, 1.17520, 1.17863, 1.17446, 1.17818), (164, 1.17815, 1.18052, 1.17810, 1.17980),
]
```
