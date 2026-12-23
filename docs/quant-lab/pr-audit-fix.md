# fix(lab): perbaikan temuan audit Quant Lab Q1–Q10 (A–I, K)

## Ringkasan
- Satu gerbang segel untuk semua jalur baca, termasuk hasil job dan daftar (A, B).
- Inferensi tidak lolos kalibrasi null pradaftar: diturunkan ke deskriptif, `review` dimatikan; domain degenerat
  `insufficient` (D, E).
- Migrasi mesin dengan lineage (C); status BOS as-of dan overlap per horizon (F); identitas komputasi (G).
- Stop-out menilai semua open serentak, paritas Rust/Python (H); kuotasi ambigu ditolak atau `fx_rate` dihormati (I).
- Tes compare memilih run per ID; `diagnosis.spec` dipisah (K).

## Yang perlu diperhatikan peninjau
- Protokol beku lama diblokir sampai "Migrasi mesin" dijalankan.
- Verdict tersimpan dari metode lama kini terbaca `insufficient`.
- Bangun ulang modul Rust (`maturin develop --release`).

## Tes
pytest 910 (Rust), 842 (jalur Python, 31 skip), cargo 28, vitest 137, Playwright 28 + 1, 20 ulangan K bersih.
Detail: `docs/quant-lab/laporan-audit-fix.md`, `docs/quant-lab/kalibrasi.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
