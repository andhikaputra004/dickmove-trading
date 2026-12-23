# Kontrak v1 yang dibaca riset Q6–Q10

Diverifikasi pada `da78ecd` terhadap kode, dipatok oleh `server/tests/test_lab_contract.py`. Berubah = tes merah.

| Artefak | Produsen | Kolom → tipe, satuan |
|---|---|---|
| Protokol beku | `service.freeze` | `digest` sha256; `plan.symbol`, `plan.holdout_start/end` ms UTC, `plan.tick` harga; `snapshot.dataset_sha256`, `partition_sha256`, `engine_sha256`, `deps` |
| Peluang | `detector.detect` | `h1_index`, `i0` indeks; `direction` -1/0/1; `status`, `bos` enum; `level`, `wick`, `pivot_price` harga; `htf_end` ms |
| Event | `runner.trade_events` | `fold`, `seq`, `trade_id` int; `arm`, `setup_id`, `type`, `order_id` teks; `observed_at`, `available_at`, `decision_at` ms UTC; `reason` |
| Harian | `runner.daily_rows` | `session_date` hari NY 17:00; `equity_close`, `net_delta`, `costs` mata uang akun; `exposure` 0..1; `quality` ok/gap; `cost_case` base/x1.5/x2 |
| Bukti utama | `runner.evidence` | `n` hari; `estimate`, `ci_low`, `ci_high` bp/hari; `p` satu sisi |
| Percobaan | `ledger` | `status`, `attempt_no`, `idempotency_key`, `trial_key`, `error` |

## Yang berbeda dari usulan brief

| Usulan brief | Di main | Akibat |
|---|---|---|
| `last_m1_index`, `pivot_confirmed_at`, `status` per event | Tidak ada; `type`/`reason` dan `pivot_at` | Q6 menghitung ulang dari partisi beku, tidak membaca event |
| `equity_open`, `cashflow`, baris rekening lintas simbol | Hanya per lengan, satu simbol | Q10 membuat ledger rekeningnya sendiri |
| Tabel fitur, label, bukti | Belum ada | Dibuat Q6 (`lab_studies`, `lab_evidence`) |
| `owner`, ACL | Aplikasi satu pengguna | D26 |

## Isolasi

Semua studi hanya menerima jalur dan hash partisi pengembangan. Tidak ada modul riset yang membuka dataset sumber.
`file_sha256` atas berkas sumber membaca byte-nya (termasuk holdout) tanpa mengurai barisnya.
