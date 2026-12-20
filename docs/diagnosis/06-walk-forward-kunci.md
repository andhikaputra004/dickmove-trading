# Diagnosis 06 — walk-forward, kriteria terkunci, evaluasi final sekali (K6.1–K6.6)

Modul: `server/app/selection.py` (logika murni), orkestrasi di `server/app/main.py`, tabel `selection_studies`, `selection_audit`, `seals`, `final_claims` di `storage.py`, UI `web/src/SelectionPanel.tsx` (di panel Backtest, "Seleksi kandidat").

## Cara pakai
1. `POST /api/selection` — strategi, dataset, timeframe, `axes` (1–2 parameter, ≤ 25 kandidat), `n_folds`, `train_ratio`, `embargo_bars`, `final_fraction` (default 0,2) dan **`criteria` (wajib)**: bobot `stability/drawdown/expectancy/sensitivity/cost`, `cost_multiplier` (default 1,5), `min_test_trades` (default 30). Kriteria disimpan dengan `saved_at` dan tidak bisa diubah. Saat ini juga periode final (ujung data, dibulatkan ke awal hari dagang) **disegel** per simbol.
2. `POST /api/selection/{id}/run` (atau job `selection`) — semua kandidat dijalankan di jendela train, jendela uji, dan jendela uji dengan biaya × `cost_multiplier`, hanya di periode pengembangan. Hasil: `ranking` dan `overfitting`. Hanya sekali per study.
3. `POST /api/selection/{id}/lock {candidate}` — hanya dari `ranked`, kandidat harus layak; tidak bisa diubah.
4. `POST /api/selection/{id}/evaluate-final` — satu kali (klaim atomik `final_claims` + mode `locked`); permintaan kedua/bersamaan → 409. Klaim terpakai juga bila run gagal. Strategi/dataset berubah sejak dikunci → 409 tanpa memakai klaim. Setelah selesai segel dibuka.
5. `GET /api/selection`, `/{id}`, `/{id}/audit`. `final` baru ada di respons setelah dievaluasi; `ranking` dan `final` tidak pernah bercampur.

## Penyegelan (K6.5)
Per simbol (bukan id dataset). Ditolak 403 bila rentang menyentuh periode final: backtest, sweep, walk-forward, multi-timeframe, cost-sensitivity (lewat `job()`), eksperimen, indikator (rentang eksplisit; rentang terbuka dipotong sebelum segel), replay chart, dan semua endpoint run (replay-sl, diagnosis, entry-exit, temuan, entry-variants, ekspor, `GET /api/backtests/{id}`) untuk run yang rentangnya menyentuh. Candle dipotong (candle yang melintasi batas tidak tampil). Setelah run selesai dicek ulang sebelum disimpan. Run lama yang sudah menyentuh periode final dicatat di `contamination`. Setiap penolakan masuk `selection_audit` (`access_denied`).

## Kriteria dan overfitting
Skor = rata-rata berbobot peringkat persentil lima komponen di antara kandidat layak (definisi lengkap di `definitions` pada respons). Tak layak (trade uji < syarat) di urutan akhir. `overfitting`: jumlah kandidat/backtest, per fold train vs uji kandidat pilihan train, penurunan %, walk-forward efficiency, peringkat OOS, porsi fold di bawah median.

## Batasan
- Penyegelan hanya lewat aplikasi; file Parquet/CSV di disk tidak dijaga.
- Satu study aktif per simbol; tidak ada jalur menghapus segel selain evaluasi final.
- Ranking memakai jendela uji di pengembangan, jadi masih bisa overfit — ditampilkan di `overfitting`; ukuran jujur hanya evaluasi final.
- Daftar run (ringkasan metrik) tetap terlihat untuk run lama; data per-trade-nya yang ditolak.
- Sweep/walk-forward lain pada simbol yang sama harus memakai `end` sebelum periode final selama study aktif.

## Cara menonaktifkan
`DICKMOVE_DIAG_SELECTION=0`: endpoint study 404, tidak ada segel baru. Segel aktif tetap berlaku (fail-closed). Revert commit menghapus fitur.

## Tes
`server/tests/test_selection.py` (40, matriks tangan), `test_selection_api.py` (17), `web/tests/selection.test.tsx` (7).
