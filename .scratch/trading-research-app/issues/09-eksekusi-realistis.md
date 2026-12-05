# 09: SL/TP, biaya, ukuran posisi

**What to build:** Hasil backtest memperhitungkan SL/TP, gap, biaya transaksi, dan ukuran posisi secara konservatif.

**Blocked by:** 08: Strategi MA cross ke chart

**Status:** done

**User stories:** 26, 27 (lihat `../spec.md`)

- [x] SL/TP diperiksa pada data dasar; keduanya kena dalam satu bar dasar berarti SL
- [x] Gap melewati level terisi di open
- [x] Spread, slippage, komisi, ukuran kontrak, modal, risiko per trade memengaruhi PnL sesuai hitungan manual
