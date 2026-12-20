# Diagnosis 05: temuan dan eksperimen

Bagian "Temuan" dan "Catatan eksperimen" di tab Diagnosis.

## Temuan (otomatis, berbasis aturan)
`GET /api/runs/{id}/findings?seed=42`. Aturan: F-GROUP (kelompok diagnosis dengan R bersih negatif), F-STOP (SL sering diikuti target), F-COST (biaya ≥ 30% bruto), F-GIVEBACK (profit tidak dipertahankan), F-NORISK (trade tanpa SL). Tiap temuan: bukti (id trade), jumlah sampel, ketidakpastian (bootstrap 95% atau Wilson), hipotesis yang bisa diuji.
**Rekomendasi hanya muncul bila bukti kuat**: n ≥ 30 dan interval kepercayaan di satu sisi. Selain itu ada alasan penahanan (mis. "sampel kecil (n=8, minimum 30)" atau "interval mencakup nol"). Di bawah 5 trade: tidak ada temuan.

## Eksperimen
Tombol "Uji hipotesis" (atau `POST /api/experiments`, job `experiment`) menjalankan baseline (run asal itu sendiri) melawan varian dengan TEPAT SATU perubahan, data/rentang/biaya sama:
- `{"type":"param","name":"..","value":..}` (satu parameter strategi), atau
- `{"type":"exclude","dimension":"session|weekday|hour|direction","values":[..]}`: blokir entry baru di kelompok itu pada waktu keputusan (exit tidak disentuh).
Perubahan ganda ditolak (400) dan tercatat. Hasil: selisih metrik, CI bootstrap selisih expectancy (seed), verdict `better`/`worse` (CI tidak memuat 0, n ≥ 30 kedua sisi), `insufficient_evidence`, `inconclusive`.

## Catatan percobaan
Semua percobaan disimpan di tabel `experiments` (juga yang gagal, ditolak, atau tanpa sinyal): versi strategi (SHA-256), hash data, konfigurasi, parameter, seed, perubahan, run baseline/varian, perbandingan, galat. `GET /api/experiments`, `GET /api/experiments/{id}`. Ulang dengan seed sama → perbandingan identik. SHA strategi/dataset berubah → 409.

## Batasan
- Dimensi regime/volatilitas/HTF belum punya tuas eksperimen.
- Overlay memblokir pada waktu keputusan; strategi pending bisa terisi di kelompok waktu lain.
- Banyak eksperimen = risiko overfitting; jangan memilih pemenang di sini. Walk-forward dan kunci ada di bagian 06.

## Menonaktifkan
`DICKMOVE_DIAG_EXPERIMENTS=0` (findings/experiments 404; catatan tetap di database). `overlay` null (default) tidak berpengaruh pada run biasa. Atau revert commit.

## Tes
`server/tests/test_findings.py` (10), `server/tests/test_experiments.py` (25), `web/tests/findings.test.tsx` (7).
