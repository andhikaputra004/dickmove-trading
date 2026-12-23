# Forward Paper P0–P2: keputusan

Sumber: [brief.md](brief.md). Andhika menyetujui P0–P2 dan di muka semua rekomendasi worker (tanpa grill).

| # | Pertanyaan | Keputusan | Alasan |
|---|---|---|---|
| P1 | Instrumen | Hanya EURUSD; rekening USD atau EUR. XAUUSD ditolak | Brief: tahan emas sampai ada spesifikasi kontrak |
| P2 | Basis harga | CSV M1 dengan OHLC bid **dan** ask (UTC). Sinyal dari bid, eksekusi dua sisi | Spread nyata per bar, tidak ditebak |
| P3 | Cara data masuk | Hanya isi berkas yang diunggah; API tidak menerima path, URL, atau nama dataset | Paper tidak bisa membaca store Lab/final |
| P4 | Partisi fisik | `DATA_DIR/paper/paper.db`, terpisah dari `app.db` dan Parquet | Isolasi |
| P5 | Segel K6/Lab | Segmen yang menyentuh periode tersegel ditolak (hanya metadata segel yang dibaca) | Mode eksplorasi tidak boleh membuka holdout |
| P6 | Mesin | Reducer inkremental baru; detektor `lab.detector.detect` dipakai pada jendela bergulir; BOS dengan aturan yang sama | Menjalankan ulang backtest tiap impor menutup posisi di EOF |
| P7 | Fill mode berkas | Open M1 pertama dengan `time >= decision_at + latency_ms` | Brief: first eligible M1 open. Latency 100 ms berarti menit berikutnya |
| P8 | Angka | Harga integer tick, uang integer mikro (1e-6) | Paritas saldo eksak |
| P9 | Proteksi | SL dicek dulu bila SL dan TP di satu bar; ditandai `ambiguous` beserta hasil TP-dulu. Pending yang terisi intrabar: TP baru dari bar berikut | Konservatif, sama dengan mesin lama (F05) |
| P10 | Gap | Lubang > `max_missing_minutes` di sesi terbuka memutus detektor, menandai hari `gap`, attempt `DEGRADED` sampai `resume` | Tidak ada fill retroaktif |
| P11 | Append-only vs eksplorasi | `prospective` hanya bila `window_start` sesudah waktu freeze nyata; selain itu `eksplorasi` | Hash lokal tidak membuktikan kapan data dipilih |
| P12 | Inferensi | Deskriptif saja: D_d harian, rata-rata dan cakupan; tanpa CI, p, atau promosi | Sesuai mandat dan D30 Lab |
| P13 | Rute | `/api/paper/…` (bukan `/paper/…`); `DICKMOVE_PAPER=0` mematikan | Konsisten dengan `/api/lab/` |
| P14 | Kode berubah | Hash kode mesin masuk manifest; beda = attempt ditolak diproses (gagal tertutup) | Sama dengan pola Lab |
| P15 | Kapan perintah berlaku | Prospektif: pada bar sejak waktu perintah diberikan (antre bila datanya belum masuk); eksplorasi: bar berikut di tape. Segel berlaku seketika | Perintah tidak boleh mengubah keputusan atas bar yang lebih lama |
| P16 | Mutu hari | `gap` > `paused` > `warmup` > `partial` > `ok`; hanya `ok` masuk D_d. `partial` pada pergantian hari hanya bila hilang > `max_missing_minutes` | Hari yang dipilih pengguna untuk dijeda tidak boleh ikut rerata |
