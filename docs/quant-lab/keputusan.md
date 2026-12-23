# Quant Lab: kartu grill dan Decision Log

Sumber: [brief.md](brief.md). Andhika menyetujui di muka semua rekomendasi dalam cakupan Q1–Q5 (Grill, Gate 1, Gate 2),
jadi tiap baris di bawah dipilih oleh worker dan langsung berlaku. Base: `origin/main` `3d43dcc` + cabang
`Andhika/feat-strategy-decision-log` (`4ab3719`, belum ada di main, di-fast-forward tanpa mengubah cabang itu).

| # | Pertanyaan | Rekomendasi terpilih | Alasan |
|---|---|---|---|
| D1 | Di mana aturan setup hidup? | Fungsi murni `detect(m15, h1, h4, params)`: acuan Python + kernel Rust | Satu sumber untuk kedua lengan, mudah diuji no-lookahead dan paritas |
| D2 | Siapa yang mengeksekusi? | Broker yang ada (`run_backtest`), jam M15 | Tidak membuat mesin kedua |
| D3 | Isolasi holdout | Partisi dev fisik (Parquet baru, baris `< batas`, `chmod 0444`, hash); proses anak hanya menerima jalur itu | Segel API saja tidak menjamin proses lokal |
| D4 | Batas holdout | Dari metadata dataset (`start`, `end`), dibulatkan ke NY 17:00, tanpa membaca data | Holdout tidak dibaca untuk menentukan batasnya |
| D5 | Segel lab | Tabel `lab_seals` terpisah, digabung ke `store.seals()`; tanpa aksi lepas di MVP | Tidak memakai slot unik segel K6; brief melarang aksi final |
| D6 | Alias simbol | Segel dicocokkan lewat simbol kanonis (`XAUUSD.m`, `XAUUSDm`, `GOLD` = `XAUUSD`) | Impor ulang dengan nama lain tidak membuka periode |
| D7 | Gap "tak terjadwal" | Jeda M15 > 75 menit yang bukan akhir pekan memutus segmen; warmup ulang | 75 menit menutup jeda harian 1 jam broker; libur ikut memutus (konservatif) |
| D8 | Kunci 24 bar | Setup baru ditolak selama `i0 - i0_terakhir <= 24` | Satu slot order: keluar waktu dan masuk baru tidak boleh di bar yang sama |
| D9 | RNG bootstrap | Counter-based SplitMix64(seed, replikasi, posisi) | Paritas bit Python (numpy) vs Rust, aman paralel |
| D10 | Stres biaya | Jalankan ulang kedua lengan pada 1,5x dan 2x spread/slippage/komisi; swap dilaporkan terpisah | Perubahan biaya bisa mengubah fill |
| D11 | Perbandingan Holm | Semua varian (digest) berbeda pada **simbol yang sama** yang pernah dijalankan, apa pun keluarganya; gagal = p 1 | Draf baru tidak boleh mereset koreksi (temuan review) |
| D12 | Anak protokol | Tepat satu perubahan semantik dari induk, `family_id` tetap | Sesuai K5 |
| D13 | AI, aksi final, Q6+ | Tidak dibuat | Di luar cakupan |
| D15 | Segel Lab dan segel K6 pada simbol yang sama | Tidak ditumpuk: freeze Lab ditolak selama study K6 belum dievaluasi final; study K6 ditolak bila rentangnya menyentuh holdout Lab | Segel Lab tidak pernah dilepas, jadi penumpukan mengunci evaluasi final selamanya |
| D14 | Decision Log MTF | Dipertahankan apa adanya; Lab punya tabel event sendiri | Brief melarang log opsional jadi bagian kunci trial |

## Kartu grill singkat

- **Apakah BOS "penyebab"?** Tidak. Yang diukur ialah kebijakan lengkap "tunggu BOS" termasuk peluang terlewat.
- **Apa yang membatalkan hasil?** Hash partisi/dataset/kode berubah, hari tidak berpasangan, atau sampel di bawah gerbang.
- **Kapan boleh disebut lolos?** Tidak pernah "lolos final". Paling jauh "lanjut ke tinjauan manusia" pada data pengembangan.
