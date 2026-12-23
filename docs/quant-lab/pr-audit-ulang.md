# fix(lab): perbaikan audit ulang Quant Lab (P0, P1 x3, P2)

## Ringkasan
- p dari periode tersegel tidak dibaca lagi: dihitung p = 1; p Holm studi tersimpan dihitung saat dibaca (P0).
- Ekspor proyek memakai resolusi simbol yang sama dengan gerbang segel; eksperimen dengan sumber tak terverifikasi
  disensor (P1).
- Satu komputasi = satu pengujian di view, Q7, dan antrean (P1).
- Rencana membedakan `complete` dari `promotable`; semua CI/p bertanda deskriptif, termasuk studi lama (P1).
- `t_tail` stabil di sekitar nol dan untuk t besar (P2).

## Yang perlu diperhatikan peninjau
- Protokol beku lama harus "Migrasi mesin" (hash `stats.py` berubah).
- `promotable` berubah arti; pakai `complete` untuk kelengkapan.
- Kalibrasi AR 0,5 masih gagal (FWER 6,24% ± 0,67): tetap deskriptif.

## Tes
pytest 937 (Rust), 869 + 31 skip (Python), cargo 28, Vitest 137, Playwright 28 + 1.
Detail: `docs/quant-lab/laporan-audit-ulang.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
