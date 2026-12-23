# Benchmark Paper (data sintetis)

`python server/tests/bench_paper.py` dengan modul Rust build release. Apple arm64, 12 core, Python 3.9.6.
"Rust"/"Python" = backend detektor `lab.detector`; reducer, broker, dan jurnal selalu Python.

| Ukuran | Python | Rust | Digest keadaan |
|---|---:|---:|---|
| Reducer 100 ribu bar M1, median 5 ulangan | 0,62 s | 0,61 s | identik |
| Reducer 1 juta bar M1, 1 ulangan | 6,26 s | 6,29 s | identik |
| Impor 20 hari (28.800 bar) ke jurnal | 0,56 s | 0,57 s | identik |
| Impor 1 hari tambahan, median 8 | 41 ms | 41 ms | identik |
| Shadow 28 hari | 0,35 s | 0,35 s | konsisten |

Ukuran DB untuk 28 hari: 14 MB. RSS puncak proses benchmark (termasuk 1 juta bar di memori): 553 MB.

## Keputusan Rust

Tidak ada kernel Rust baru.

- Pemakaian nyata ±1.440 bar per hari; impor harian 41 ms.
- Profil reducer 100 ribu bar: waktu tersebar di `_bar`, `apply`, JSON digest, `session_date`, `on_bar`. Tidak ada
  satu kernel komputasi yang dominan.
- Detektor berjalan sekali per jam data pada jendela kecil, jadi backend Rust tidak terlihat pengaruhnya.
- Hotspot nyata impor massal adalah `strptime` (0,21 s dari 0,62 s). Diganti `fromisoformat`: parse 0,14 s.

Syarat port dari brief (≥30% waktu **dan** prototipe memangkas median end-to-end ≥20%) tidak dibuktikan; prototipe
tidak dibuat. Tidak diukur: p50/p95/p99 ingest-ke-commit, waktu fsync terpisah, cold/warm (tidak ada feed real-time).

## Paritas

- Python vs Rust: digest per input sama persis (waktu, seq, tick, saldo, status).
- Lengan C vs `run_backtest` (mesin bar lama), dua seed, latency 0: waktu dan harga entry/exit sama persis.
- Setup dan BOS vs `detector.detect` batch: sama persis.
- Tidak ada statistik float yang perlu toleransi 1e-8: D_d dihitung dari integer, di Python saja.
