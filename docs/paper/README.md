# Forward Paper Trading (P0–P2): SIMULASI LOKAL

Uji prospektif dua rekening simulasi: **C** masuk langsung sesudah sweep H1 searah H4, **B** menunggu BOS M15.
EURUSD, data dari berkas, fill buatan lokal. Tidak ada koneksi broker, order nyata, atau kredensial.

## Pakai

1. Tombol **Paper** (tidak perlu dataset).
2. Isi sumber, hak pakai, modal, unit, jendela, lalu **Bekukan protokol**. Jendela yang dimulai sesudah waktu freeze
   = `prospektif`; selain itu `eksplorasi`.
3. Unggah segmen CSV (UTC): `time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close`,
   waktu berbentuk `2027-01-11T12:00:00Z`, hanya menit saat pasar buka, harga kelipatan 0,00001.
4. **Periksa replay** menjawab "replay konsisten". "Bukti prospektif cukup" selalu **tidak** (mode deskriptif).

`DICKMOVE_PAPER=0` mematikan semua rute `/api/paper/`. Data: `DATA_DIR/paper/paper.db`.

Dokumen: [laporan](laporan.md), [keputusan](keputusan.md), [kontrak](kontrak.md), [benchmark](benchmark.md),
[plan](plan.md), [brief](brief.md), bukti UI di `bukti/`.
