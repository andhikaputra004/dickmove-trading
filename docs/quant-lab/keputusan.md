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

## Q6–Q10

Sumber: [brief-q6-q10.md](brief-q6-q10.md). Semua disetujui di muka; base `origin/main` `da78ecd`.

| # | Pertanyaan | Rekomendasi terpilih | Alasan |
|---|---|---|---|
| D16 | Apa yang masuk hash mesin percobaan? | Hanya berkas penentu hasil (`detector`, `runner`, `stats`, `data`, `spec` + mesin), bukan seluruh `lab/*.py` | Menambah modul riset tidak boleh membatalkan protokol beku. Protokol yang dibekukan sebelum merge ini harus diduplikasi satu kali (diblokir dengan pesan, tidak diam-diam) |
| D17 | Data yang dibaca studi Q6/Q7/Q10 | Hanya partisi pengembangan milik protokol beku, diperiksa hash-nya di proses anak | Satu pintu isolasi; tidak ada jalur baru ke dataset |
| D18 | Apakah IC Q6 jadi syarat promosi? | Tidak. Diagnosis sekunder: CI saja, tanpa p | Tidak menambah keluarga uji; estimand primer tetap Q7 |
| D19 | Cross section Q6 | Dinonaktifkan dengan alasan sampai ada 10 simbol | Sesuai brief |
| D20 | Model rezim | Ambang volatilitas 20 sesi, kuantil 75% train. Markov laten ditunda | Sesuai brief; badge hanya `filtered` |
| D21 | Rekening bersama Q10 | Simulator kejadian M1 sendiri (acuan Python + Rust) yang harus sama persis dengan broker lama pada satu simbol | Menjumlah broker independen menggandakan kapasitas |
| D22 | Konversi kurs Q10 | Kuotasi = mata uang akun, kurs tetap, atau kebalikan harga sendiri. Triangulasi ditolak | Tidak ada histori kurs teruji; gagal tertutup |
| D23 | Optimizer | Min-variance Ledoit–Wolf (target skalar), grid simpleks, κ pra-daftar, bobot beku per fold; fallback 1/N ditandai | Deterministik, tanpa dependensi baru |
| D24 | Antrean Q9 | Daftar tetap protokol beku, manifest disetujui lewat digest, satu lokal, retry infrastruktur 1x | Pencarian adaptif ditunda sesuai brief |
| D25 | Asisten Q8 | Default `rules` deterministik. Model lokal opsional hanya lewat loopback (`DICKMOVE_LAB_MODEL_URL`); penyedia luar tidak ada | Keluaran model lewat validator yang sama; server merender angka |
| D26 | Kepemilikan / ACL | Aplikasi satu pengguna: batas izin = keluarga protokol | Tidak ada akun untuk diisolasi |
| D27 | Rute API | Tetap di bawah `/api/lab/` (bukan `/lab/v1/`) | Konsisten dengan Q1–Q5 |

### Kartu grill Q6–Q10

- **Apa yang boleh disimpulkan dari IC?** Urutan, bukan sebab, dan bukan alasan promosi.
- **Kalau resampling terlihat meyakinkan, apakah risikonya sudah tertutup?** Tidak. Hari yang diacak ulang tidak membuat krisis baru, dan penutupan harian bisa melewatkan stop-out intraday.
- **Kapan hasil portofolio tidak sah?** Kurs kosong, gap tak terjadwal saat posisi terbuka, atau panel train terlalu pendek untuk optimizer (dipakai 1/N, ditandai).
- **Bisakah antrean atau asisten membuka holdout?** Tidak. Keduanya hanya memanggil jalur yang sudah dijaga segel, dan tidak punya aksi final.


### Penyesuaian saat implementasi Q6–Q10

| Terkait | Yang dibangun | Alasan |
|---|---|---|
| D21 | Satu order pada rekening kosong: ditolak utuh bila margin > saldo (aturan broker lama). Beberapa order: diperkecil pro rata dengan komisi dicadangkan | Paritas satu simbol menuntut aturan lama |
| D23 | κ dipra-daftar oleh pengguna, bukan ditala di inner train; bobot train dihitung per lengan; rebalance per fold | Lebih sedikit derajat bebas; rebalance mingguan ditunda |
| D24 | Konkurensi 1 (contoh brief: 2). Manifest menerima `protocol_ids`; digest tiap protokol dipatok di dalam manifest | Satu proses anak memudahkan pembukuan budget dan batal |
| D25 | Niat terbatas `shorter_wait`/`longer_wait` (`wait_bars` 1–8) | Satu parameter, dapat diperiksa penuh |

## Perbaikan audit Q1–Q10

Disetujui di muka (tanpa grill); base `891efcf`. Sumber: audit independen 23 Desember 2026.

| # | Pertanyaan | Keputusan | Alasan |
|---|---|---|---|
| D28 | Di mana segel diperiksa? | Satu `Gate` (`app/sealing.py`), saat **membaca**; daftar disensor dengan daftar-izin kolom identitas; cek ulang sesudah hitungan | Cache dan turunan tidak bisa mendahului freeze |
| D29 | Hasil job inline | Rentang sumber dicatat saat submit, diperiksa saat `/result` | Tidak perlu menyimpan ulang hasil |
| D30 | Inferensi | Praregistrasi → semua kandidat gagal → `batch-t-20` dilaporkan sebagai deskriptif, `review` mati | Toleransi tidak diubah sesudah melihat hasil |
| D31 | p metode lama | Dibaca sebagai 1 di Holm; verdict `insufficient` | p yang terlalu kecil bisa menurunkan koreksi percobaan lain |
| D32 | Migrasi mesin | Endpoint terpisah, draf dan batas holdout disalin, digest baru, lineage; dihitung sebagai pembanding baru | Aturan varian biasa tidak berubah; konservatif untuk Holm |
| D33 | Status BOS | Tersedia di bar tembus; selain itu di akhir jendela tunggu (juga untuk invalidasi/gap) | Tidak pernah lebih awal dari kenyataan |
| D34 | Identitas komputasi | Isi data + aturan efektif + periode + versi; `dataset_id` hanya asal | Alias tidak memakai budget atau keluarga Holm dua kali |
| D35 | Prioritas stop-out serentak | Rugi mengambang terbesar, seri simbol; hanya bila ≥ 2 posisi | Paritas satu simbol dengan broker lama tetap |
| D36 | Kuotasi ambigu | Portofolio menolak tanpa `fx_rate`; `fx_rate` eksplisit juga dihormati mesin tunggal; tanpa `fx_rate` mesin tunggal tetap 1 | Run lama tidak berubah |
| D37 | Tes compare flaky | Perbaiki tes (pilih per ID), bukan produk | Akar masalah: refresh riwayat datang sesudah klik pertama; aplikasi menyimpan pilihan per ID |

## Audit ulang Q1–Q10 (P0, P1 ×3, P2)

Disetujui di muka (tanpa grill); base `f14d4ce`. Sumber: audit ulang independen 23 Desember 2026.

| # | Pertanyaan | Keputusan | Alasan |
|---|---|---|---|
| D38 | Percobaan tersegel di keluarga Holm | Tetap dihitung, sebagai p = 1, hasilnya tidak dibaca | Holm naik monoton terhadap tiap p, jadi 1 memberi batas atas tanpa melihat angka tertutup. Alternatif (menahan seluruh keluarga) membuat hasil terbuka tak terbaca selamanya |
| D39 | Studi Q7 tersimpan | p Holm dan tanda deskriptif dihitung saat **membaca**; blob tersimpan tidak diubah | Segel bisa muncul sesudah studi; kode lama tidak menulis tanda |
| D40 | Draf asisten tersimpan | Klaim "p Holm" hanya ditampilkan selama masih sama dengan katalog sekarang | Angka itu turunan seluruh keluarga |
| D41 | Sumber eksperimen | Disensor bila ada run yang tak bisa diperiksa, kecuali catatan masih menyebut dataset dan rentang yang dipakai keduanya | Data kedua run sama; rentang itu cukup untuk memeriksa segel |
| D42 | Anggota keluarga | `computation_key` di view, Q7, dan `confirmatory_tests`; versi hasil migrasi tetap pembanding baru (D32) | Satu definisi di semua jalur |
| D43 | `promotable` | Field baru `complete`; `promotable` = lengkap, terkalibrasi, dan semua verdict `review` | "Lengkap" bukan "layak disimpulkan" |
| D44 | `t_tail` | Logaritma diambil dari x atau 1−x, mana yang kecil, dihitung langsung | Stabil di kedua ujung |
| D45 | `instruments.py` (instrumen asing tanpa kurs = 1) | Dicatat di batasan, tidak diubah | Mengubahnya mengubah run lama (D36) dan hash mesin |

## Audit pascamerge `2e87d14`

Disetujui di muka (tanpa grill); base `2e87d14`. Sumber: audit independen pascamerge 23 Desember 2026.

| # | Pertanyaan | Keputusan | Alasan |
|---|---|---|---|
| D46 | Siapa yang mengizinkan riwayat draf dibaca? | Segel tiap sumber yang dikutip (baris bukti → percobaan → rentang efektif), saat baca. Versi mesin dan teks klaim tidak dipakai | Katalog hanya memuat mesin sekarang, jadi "tidak ada di katalog" tidak berarti boleh |
| D47 | Isi catatan yang ditahan | Daftar-izin identitas; tanpa claims, diff, change, reason, hash input, id bukti. `action` tetap | Jawaban tidak boleh bergantung pada angka tersegel; `action` kontrak lama |
| D48 | Domain < 20 hari | Nol batch; harinya keluar dari estimasi, SE, gerbang autokorelasi dan stres; dilaporkan | Praregistrasi v1: batch per domain, panjang ≥ L |
| D49 | Pembobotan dan domain tanpa batch | Bobot sama per hari terpakai; tanpa batch sama sekali: rerata semua hari, tanpa CI, p = 1 | Estimasi dan sebaran memakai hari yang sama |
| D50 | Gerbang | ≥ 4 batch per fold; ≥ 50%% hari masuk batch; gerbang acak dan autokorelasi dipertahankan | Tidak melonggarkan apa pun |
| D51 | Versi metode | `batch-t-v2`; p v1 dibaca 1 (D31). Studi Q7/Q10 lama: peringatan, p Holm = 1, bukti `insufficient` | p lintas gap tidak boleh menurunkan koreksi |
| D52 | Kalibrasi | Praregistrasi v2 sebelum simulasi, satu kandidat L = 20, seed 31001 dan 31002; skenario tanpa CI dianggap gagal | Tidak menala sesudah melihat hasil |
| D53 | `t_tail` jauh | \|t\| > 1e100: logaritma x = df/t² tanpa mengkuadratkan | Berlaku untuk semua df, tidak hanya Cauchy |
| D54 | Peringatan 1/(R+1) Q7 | Dihapus, juga dari studi tersimpan saat dibaca | p Q7 analitik (batch t); R tidak menentukan resolusinya, dan jumlah pembanding tersimpan bisa usang |

## Audit pra-merge `434cceb`

Disetujui di muka (tanpa grill). Sumber: audit independen pra-merge 23 Desember 2026. Menggantikan D47.

| # | Pertanyaan | Keputusan | Alasan |
|---|---|---|---|
| D55 | p bergantung pada apa? | Baris bukti p menyimpan `depends_on`: semua percobaan yang hasilnya dibaca koreksi Holm saat baris dibuat. Masuk hash id bukti | Segel sumber lain mengubah p tanpa menyentuh sumber draf |
| D56 | Kapan p disensor? | Ada anggota `depends_on` yang tertutup atau tak bisa diperiksa, atau `depends_on` tidak ada. Diputuskan hanya dari keterbukaan, tanpa membandingkan angka. Yang hilang: klaim p, id-nya, `input_sha256`. Klaim lain tetap | Hasil perbandingan itu sendiri membocorkan urutan p |
| D57 | Draf `local-model` dengan p tertutup | Ditahan seluruhnya | Model melihat p, jadi semua jawabannya bisa bergantung padanya |
| D58 | Status catatan yang ditahan | `withheld` di riwayat, `assist_withheld` di jejak audit; tanpa `action`, `model`, `reviewer`, anak tersimpan. Simpan dijawab sama. Tabel audit internal utuh | Satu status netral di semua proyeksi baca |
| D59 | Panggilan model gagal | Reservasi memuat permintaan dan id bukti; gagal dicatat `assist_failed` | Supaya segel bisa menahannya sama seperti abstain tanpa model |
| D60 | Daftar studi | `sources` dan `error` dibuang bila partisi salah satu protokol tersegel atau tak terverifikasi | `daily_sha256` adalah hash deret tersegel |
| D61 | Populasi estimasi | `population` (total, dipakai, dikecualikan, rerata semua hari, rerata hari dipakai, fallback) di percobaan, Q7, Q8, Q10, manifest, UI. `n` bukti = hari di balik estimasi | Hari yang dibuang bisa membalik tanda |

## Audit lanjutan 173db6b (2026-12-23)

Semua keputusan di bawah adalah rekomendasi yang disetujui otomatis oleh Andhika (brief tugas).

1. **Kunci segel (P0).** `Store.seal_lock()` adalah kunci tulis pada database terpisah `data/seals.lock`, jadi berlaku
   juga antar proses. Penulis segel (freeze, migrasi, study seleksi) memegangnya. Jawaban draf diperiksa ulang di
   bawahnya sesaat sebelum dikembalikan; simpan diperiksa dan dibuat di bawahnya; katalog bukti, riwayat draf dan
   audit dibaca di bawahnya. Titik urutnya adalah pemeriksaan terakhir: freeze yang selesai lebih dulu selalu terlihat,
   freeze yang menunggu terjadi sesudah jawaban terbentuk. Byte yang sedang dikirim tidak bisa ditarik lagi.
2. **Gagal model sesudah segel.** Bila sumber tertutup saat model gagal, jawabannya proyeksi `withheld` (200), bukan
   error: error hanya muncul bila model ditanya, jadi ia memberi tahu bahwa ambang mutu dilewati.
3. **Proyeksi tersensor diperkecil (P1)** menjadi `id`, `parent_id`, `created`, `action`, `withheld`. `intent`, `engine`,
   `schema`, `limits` dibuang karena reservasi 434cceb tidak memilikinya.
4. **Reservasi lama tanpa daftar sumber** (tanpa kunci `evidence_ids`) disensor selalu, juga sebelum segel: asalnya
   tidak bisa dibuktikan. Tidak ada baris yang ditulis ulang (dipilih sensor, bukan migrasi data).
5. **Audit publik** menampilkan satu entri `assist_withheld` berdetail `draft_id` saja untuk tiap permintaan yang
   disensor, juga bila tabel tidak punya entri. `seq` publik adalah nomor urut dalam tampilan itu, bukan nomor tabel.
6. **Anak tersimpan (P2): relasi dipertahankan, bukan kerahasiaan penuh.** Yang boleh tetap terlihat sesudah segel:
   `parent_id`/`family_id`, isi draf anak (termasuk perubahan aturannya) dan namanya. Yang tidak boleh: bahwa asisten
   yang mengusulkan, id draf, id bukti, hash masukan, klaim, `reviewer`, tautan draf → anak. Alasan: anak adalah
   tindakan pemilik yang dibuat saat sumber masih terbuka, identik dengan duplikasi manual, dan relasi itu dasar hitungan
   multiplisitas keluarga (menyembunyikannya melemahkan koreksi dan aturan freeze "satu perubahan").
   **Sisa yang diterima:** adanya anak yang berbeda dua bar dari induknya memberi petunjuk bahwa pemilik pernah
   menerima draf, artinya bukti saat itu cukup.
7. **Route angka Lab lain ikut dikunci** (temuan reviewer, direproduksi pada `GET /attempts/{id}`). Hitungan berjalan
   tanpa kunci, lalu jawabannya dibaca ulang di bawah kunci. Route di luar Lab tidak diubah (di luar cakupan).
8. **Antrean FIFO dan 503** untuk kunci segel, supaya pembacaan beruntun tidak membuat freeze gagal.
9. **Kalibrasi v3 tidak diaktifkan** walau lolos kriteria wajib: `stats.py` tidak diubah, `CALIBRATED = False`.

## Verifikasi 15ed63f (2026-12-23)

Rekomendasi yang disetujui otomatis oleh Andhika.

1. **Batas ketat: body final, bukan saat baca.** Route Lab membangun body (JSON/CSV/manifest) di dalam kunci segel.
   Semua route `/api` lain divalidasi ulang saat body selesai: segel baru sejak permintaan masuk → 409. Dipilih tolak,
   bukan potong ulang, supaya satu aturan menutup semua format (candle, replay, ekspor, laporan, Paper).
2. **Tulis yang tersalip** dijawab 409 dengan `stored_id` bila ada. Tulis yang jawabannya tidak memuat hasil pasar
   (unggah dataset, job, gambar, catatan project, pembuatan study, route Lab) tidak diperiksa di lapisan ini.
3. **Teks error sumber tertutup** diganti satu kalimat tetap di audit protokol, daftar protokol, view percobaan, alasan
   antrean, dan error job Lab. Sumber yang hilang dianggap tertutup. Job Lab lama tanpa catatan sumber selalu
   disembunyikan. Tabel internal tidak diubah.
4. **Migrasi**: cari, tulis, dan segel satu kesatuan di bawah kunci; record anak dan segelnya satu transaksi; partisi
   dihapus hanya bila anak tidak tersimpan.
5. **FIFO antarproses tidak dibuat**: butuh antrean berkas tersendiri, bukan perbaikan kecil, dan aplikasi ini satu
   proses server.
6. **Toleransi v3 dan warning matmul**: [erratum](kalibrasi-praregistrasi-v3-erratum.md). Kode inferensi tidak diubah.
