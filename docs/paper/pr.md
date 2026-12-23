# feat(paper): forward paper trading lokal P0–P2 (SIMULASI LOKAL)

Basis: `main` (`2e87d14`). Branch: `Andhika/paper-trading-p0-p2`.

## Isi
- Protokol beku (`protocol_id` SHA-256), kalender New York, ledger SQLite terpisah.
- Reducer M1 bid/ask, detektor Lab yang sama untuk dua lengan, broker virtual.
- Impor segmen idempoten, karantina, shadow replay, D_d harian deskriptif.
- Halaman **Paper** tanpa dataset. `DICKMOVE_PAPER=0` mematikan.

Tidak ada broker, order nyata, kredensial, feed real-time, atau promosi inferensial.

## Verifikasi
Lihat `docs/paper/laporan.md`. Repo tanpa CI; suite dijalankan lokal.

## Sesudah merge
Tidak ada perubahan Rust; modul tidak perlu dibangun ulang karena PR ini.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
