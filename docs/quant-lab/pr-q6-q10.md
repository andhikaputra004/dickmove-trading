# Quant Lab Q6–Q10: diagnosis faktor, ketahanan, rekening bersama, antrean, asisten

## Isi
- Q6: Factor Explorer (IC peringkat, CI blok hari, bucket net).
- Q7: Monte Carlo berpasangan, sensitivitas blok/biaya, Holm, rezim volatilitas.
- Q10: satu rekening lintas simbol (acuan Python + kembaran Rust, sama dengan broker lama pada satu simbol).
- Q9: antrean eksperimen tetap dengan persetujuan digest dan budget.
- Q8: asisten draf satu parameter; default tanpa model; tidak ada penyedia luar.
- Layar: lima bagian baru di tab Lab; studi berjalan sebagai job.

Panduan: `docs/quant-lab/q6-q10.md` · keputusan: `keputusan.md` · angka: `benchmark.md` · laporan:
`laporan-q6-q10.md` · screenshot: `bukti/research-*.png`.

## Verifikasi (lokal; repo belum punya workflow CI)
- `pytest server`: 887 lulus (Rust), 822 lulus + 30 skip (`DICKMOVE_RUST_ENGINE=0`)
- `cargo test --workspace`: 28 lulus · vitest 137 lulus · typecheck dan `vite build` hijau
- Playwright: 27 lulus, 2 gagal di luar perubahan ini: `app.spec.ts:458` (tercatat sejak Q1–Q5) dan
  `diagnosis.spec.ts:30` (gagal juga di `origin/main` `da78ecd`)
- Holdout hanya diuji dengan data sintetis.

## Perlu diketahui sebelum merge
- **Protokol Lab yang sudah beku harus diduplikasi satu kali**: hash mesin kini hanya mencakup berkas penentu hasil,
  jadi nilainya berubah. Percobaan pada protokol lama diblokir dengan pesan.
- CI bootstrap terlalu sempit saat autokorelasi harian positif (lihat `benchmark.md`).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
