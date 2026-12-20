# Diagnosis 03: replay setelah SL

Bagian "Replay setelah SL" di tab Diagnosis: untuk tiap trade yang berakhir di SL, apakah harga menyentuh target awal dalam N candle setelahnya?

## Pakai
1. Buka tab Diagnosis pada run yang punya trade SL, isi N (default 20 candle timeframe run), tekan **Replay**.
2. Baca kategori: *Target tercapai*, *tidak tercapai*, *terpotong* (data run habis, tidak bisa dinilai), *tanpa target*, *urutan tidak jelas*. Hit rate dihitung hanya dari kasus yang bisa dinilai.
3. API: `GET /api/runs/{id}/replay-sl?n=20&include_trail=false`; CSV: `…/replay-sl.csv`.

## Aturan
- Jendela = N candle (kalender) mulai setelah menit bar exit, dibatasi data run (`run.last`): tidak melewati batas periode (termasuk bagian test dari split train/test).
- Target = `tp` awal. Long: high ≥ tp; short: low + spread ≤ tp.
- `ambiguous_order`: bar exit sudah menyentuh target; mesin menetapkan SL menang, urutan sebenarnya tidak diketahui.
- Gerakan lanjutan dalam R awal dari harga exit: `max_favorable_r`, `max_adverse_r`, `final_move_r`.

## Batasan
Replay hanya menjawab apakah level tersentuh. Tidak ada re-entry, biaya, atau perubahan PnL. Bar M1; urutan di dalam bar tidak diketahui.

## Menonaktifkan
`DICKMOVE_DIAG_REPLAY=0` (endpoint 404). Atau revert commit. Run, PnL dan sinyal tidak pernah disentuh.

## Tes
`server/tests/test_replay_sl.py` (16), `web/tests/replaysl.test.tsx` (6).
