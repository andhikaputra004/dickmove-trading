# 04: Replay candle

**What to build:** Saya bisa memilih satu candle sebagai titik awal, lalu memutar ulang pergerakan harga tanpa melihat masa depan, termasuk saat berganti timeframe.

**Blocked by:** 03: Timeframe, muat bertahap, indikator

**Status:** done

**User stories:** 11-15 (lihat `../spec.md`)

- [x] Pilih candle awal, play, pause, step, kecepatan, keluar
- [x] Server tidak mengirim data sesudah posisi replay
- [x] Ganti timeframe mempertahankan posisi; candle besar tampil parsial
- [x] Indikator hanya memakai data sampai posisi
