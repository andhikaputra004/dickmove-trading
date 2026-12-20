# Tes GUI headless (Diagnosis 01–06)

`web/e2e/diagnosis.spec.ts` + `web/playwright.diag.config.ts` + `web/e2e/seed_diag.py`. Chromium headless, data sintetis XAUUSD 25 hari di folder sementara (tidak menyentuh data asli), satu run lama tanpa capture di-seed lebih dulu.

Jalankan: `cd web && npx vite build && PYTHON=<venv>/bin/python npx playwright test -c playwright.diag.config.ts` (port 8791). Screenshot masuk `web/test-results/diagnosis/`; salinan bukti ada di `docs/diagnosis/screenshots/`.

Alur: run baru → tab Diagnosis (7 dimensi, rekonsiliasi, klik grup → trade, lompat ke chart) → replay SL → entry/exit (+stress biaya, variasi entry) → temuan + eksperimen → empat ekspor + CSV diagnosis/replay → run lama (badge "Data capture tidak lengkap", Diagnosis menjelaskan, ekspor tetap jalan) → seleksi (form, segel, ranking, overfitting, kunci, evaluasi final, evaluasi kedua 409, audit).

Bug yang ditemukan tes ini dan sudah diperbaiki: (1) class CSS `.selection` panel seleksi bertabrakan dengan toolbar chart sehingga ringkasan panel menimpa topbar; (2) run lama hanya diberi tahu di tab Diagnosis, tidak ada tanda di hasil; (3) tabel seleksi terpotong di kolom sempit.
