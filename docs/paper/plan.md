# Plan P0–P2 (gelombang, TDD)

| Gelombang | Isi | Tes utama |
|---|---|---|
| G1 (P0) | `paper/calendar.py`, `paper/protocol.py` | DST dua arah, libur, digest stabil, manifest ketat |
| G2 (P1) | `paper/money.py`, `paper/broker.py` | market/limit/stop, gap, ambigu, biaya, swap triple, margin, FX |
| G3 (P1) | `paper/reducer.py`, `paper/journal.py`, `paper/service.py` | paritas detektor batch, pembanding `run_backtest`, crash, fencing, hash rusak |
| G4 (P2) | segmen, `paper/shadow.py`, daily, `paper/api.py` | duplikat/overlap, satu vs banyak segmen, diff pertama, isolasi |
| G5 (P2) | `web/src/PaperPanel.tsx`, e2e | SIMULASI LOKAL tanpa dataset |
| G6 | benchmark, laporan | release vs Python, paritas |

Matriks penerimaan brief yang di luar P0–P2 (tick, reconnect, sleep, stale quote per tick) tidak diuji di sini.
