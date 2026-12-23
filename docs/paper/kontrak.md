# Kontrak Paper terhadap main `2e87d14dbc`

Dipetakan sesudah merge perbaikan audit ulang Quant Lab. Yang Paper pakai dari kode lain:

| Simbol | Pemakaian | Dipatok oleh |
|---|---|---|
| `lab.detector.detect`, `Params`, `VERSION` | peluang untuk dua lengan, jendela bergulir | `test_paper_reducer.py::test_setups_and_bos_equal_the_batch_lab_detector` |
| `lab.spec.Rule`, `canonical`, `digest` | aturan dan `protocol_id` | `test_paper_protocol.py` |
| `lab.service.deps` | catatan dependensi di manifest | – |
| `aggregate.aggregate` (hanya di tes) | batas M15/H1/H4 sama | `test_buckets_equal_the_chart_aggregation_across_dst` |
| `backtest.run_backtest` (hanya di tes) | pembanding lengan C | `test_control_arm_equals_the_existing_bar_engine` |
| `sealing.Gate.sealed` | menolak segmen yang menyentuh segel | `test_a_segment_that_touches_a_sealed_period_is_refused` |

Audit ulang tidak mengubah `detector.py` atau `spec.py`.

## Usulan brief → Paper

| Brief | Paper | Catatan |
|---|---|---|
| protocol, attempt | tabel `protocol`, `attempt`, `lease` | |
| input (seq, hash berantai) | `input` | bar M1 atau perintah; tanpa quote per tick (P3) |
| event (seq, ordinal) | `event`, `step` (digest per input) | |
| order, execution, posting | event `order`/`fill`/`exit`, tabel `posting` | satu order per lengan |
| checkpoint, daily, diff | `checkpoint`, event `daily`, hasil `reconciliation` | diff dihitung, tidak disimpan |
| `POST /paper/...` | `/api/paper/...` | lihat keputusan P13 |

Q6–Q10 tidak membaca hasil Paper, dan Paper tidak membaca store Lab.
