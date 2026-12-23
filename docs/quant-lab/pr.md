# Quant Lab Q1–Q5: uji berpasangan kontrol vs BOS pada data pengembangan

## Isi
- Q1: protokol beku, registry percobaan append-only, partisi dev fisik read-only, segel holdout (tahan alias simbol).
- Q2: builder hipotesis; detektor sweep H1 / pivot M15 / BOS (Python + Rust paritas); eksekusi lewat broker yang ada.
- Q3: deret harian berpasangan (hari datar ikut), biaya dan stres, stationary bootstrap, Holm, gerbang.
- Q4: tab Lab: status, fold, funnel, bukti per peluang, replay, ekspor, audit.
- Q5: benchmark, simulasi cakupan, regresi.

Panduan: `docs/quant-lab/README.md` · keputusan: `keputusan.md` · angka: `benchmark.md` · screenshot: `bukti/`.

## Base
Dikerjakan di atas `Andhika/feat-strategy-decision-log` (`4ab3719`); cabang itu lalu masuk `main`, dan `main`
(`3f4960d`) di-merge ke branch ini. Cabang decision-log tidak diubah.

## Verifikasi (lokal; repo belum punya workflow CI)
- `pytest server`: 692 lulus (Rust), 646 lulus + 24 skip (`DICKMOVE_RUST_ENGINE=0`)
- `cargo test --workspace`: 26 lulus · vitest 137 lulus · typecheck dan `vite build` hijau
- Playwright: lab, decisions, diagnosis lulus. `app.spec.ts:458` ("validation, cost sensitivity and run comparison")
  gagal tidak menentu; di `4ab3719` tanpa perubahan ini gagal 4 dari 4 kali.
- Dua review oleh agent segar: 15 temuan, diperbaiki kecuali yang tercatat di Batasan.
- Holdout hanya diuji dengan data sintetis; tidak ada data asli yang dibuka.

## Perlu diketahui sebelum merge
- **Freeze di Lab menyegel ujung data simbol itu di seluruh aplikasi dan tidak bisa dilepas dari UI.**
- Dengan autokorelasi harian positif, CI bootstrap terlalu sempit (lihat tabel kalibrasi di README).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
