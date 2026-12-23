# fix(lab): post-merge audit of the Quant Lab (draft history leak, batches per domain, t tail)

- **P0**: `GET /api/lab/drafts` now checks the seal of every source a draft quotes, whatever engine computed it. A
  sealed or unverifiable source returns only the record's identity and `withheld: true`.
- **P1**: `batch-t-v2` batches per domain and fold, as pre-registered; short stretches are left out and reported.
- **P2**: `t_tail` stays accurate beyond |t| = 1e100.
- Q7 no longer warns about 1/(R+1) (its p is analytic); stored studies of the retired method are flagged.
- The v2 calibration (pre-registered, seeds 31001 and 31002) **fails**, so inference stays descriptive.

Behaviour changes: frozen protocols need "Migrasi mesin" (engine hash changed); `batch-t-v1` results read as
`insufficient`, p = 1.

Report: `docs/quant-lab/laporan-audit-pascamerge.md`.

Pre-merge audit: p values are censored by their whole correction family, one neutral status for withheld drafts,
the study list keeps no hash of a sealed series, and the estimate population is shown everywhere.

Tests: pytest 1068 (Rust) and 1000 + 31 skipped (Python engine), cargo 28, Vitest 141, Playwright 29 + 1.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
