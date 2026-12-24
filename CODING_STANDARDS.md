# Standar review

Untuk reviewer. Berlaku pada setiap diff yang menyentuh data pasar, segel, atau API. Kontraknya:
`docs/quant-lab/kontrak-segel.md`. Pola yang bisa dicek mesin ada di `scripts/check_invariants.py`
dan `server/tests/test_seal_invariants.py`; di sini hanya hal yang butuh penilaian.

## 1. Sibling parity

Sebelum menerima perbaikan, sebutkan semua kembarannya dan periksa masing-masing:

- `GET` berubah: cek `POST`, job latar, ekspor, ringkasan proyek, dan daftar yang membaca data sama.
- `freeze` berubah: cek `migrate`, `POST /api/selection`, impor dan perintah Paper.
- `locked` berubah: cek `final`, `final.run_id`, run final, dan job atas run itu.
- Perbaikan di Lab: cek Paper dan jalur non-Lab (dan sebaliknya).

## 2. Time-boundary semantics

- Batas rentang adalah akhir data yang benar-benar dibaca: `bars["end"]`, `data_end`, `request_end`.
  Waktu buka candle atau durasi nominal bukan batas.
- Riwayat (warmup, `ctx.tf`) dibatasi `history_from`, juga bila `start` sesudah `final_end`.
- Uji dengan data kasar (H1, H4, D1), W1, pergantian jam (DST), dan segel di tengah bar.

## 3. Post-review closure

Setiap commit sesudah review, termasuk perbaikan atas temuan, direview ulang. Selesai hanya bila satu
putaran penuh atas diff terakhir tidak punya temuan. Catat tiap putaran (SHA, temuan) di laporan.

## 4. UI null-safety

Setiap field yang server bisa kirim `null` karena disensor:

- komponen React tidak merender teks `null`, `undefined`, atau `NaN`;
- tidak meminta detail yang pasti `403`;
- punya label yang mengatakan data disembunyikan, dan tes Vitest untuk keadaan itu.

## Bukti

Tes baru harus pernah merah pada kode tanpa perbaikan (salinan di `/tmp`, bukan worktree) dan punya
kontrol yang lulus. Perbandingan berpasangan tidak melihat nilai tersegel yang kebetulan sama di dua
dunia: untuk itu tulis asersi langsung.
