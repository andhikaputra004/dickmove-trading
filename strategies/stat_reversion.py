"""Mean reversion yang hanya jalan saat harga terbukti stasioner.

Dari github.com/andhikaputra004/quant-trading-math (MIT), level 5 (time series): uji ADF dan half-life
disalin ke sini supaya hanya butuh numpy.

  Gerbang : dalam `window` candle terakhir, statistik ADF < `adf_crit` (-2.86 = 5%) DAN half-life ada di
            antara `min_half_life` dan `max_half_life` candle. Selain itu strategi diam.
  Masuk   : z-score close terhadap rata-rata window <= -z_entry (long) atau >= z_entry (short).
  Keluar  : z-score kembali ke dalam +-z_exit, kena stop ATR, atau trade lebih lama dari
            `time_stop_hl` x half-life.

Catatan jujur: ADF diuji pada setiap candle, jadi sebagian lolos hanya karena kebetulan (uji berganda),
dan mean reversion kalah di pasar yang bertren. Nilai hasilnya dengan latih/uji, bukan satu run.
Isi "Risiko per trade %" di backtest agar ukuran posisi mengikuti jarak stop.
"""
import math

import numpy as np

PARAMS = {
    "window": 100, "z_entry": 2.0, "z_exit": 0.3,
    "adf_crit": -2.86, "min_half_life": 2, "max_half_life": 40,
    "atr": 20, "atr_stop": 3.0, "time_stop_hl": 2.0, "allow_short": True,
}


def adf_statistic(y):
    """t-statistic of gamma in  dy_t = a + gamma * y_{t-1} + e_t  (qtmath.adf_statistic, lags=0)."""
    dy = np.diff(y)
    x = np.column_stack([np.ones(len(dy)), y[:-1]])
    beta, *_ = np.linalg.lstsq(x, dy, rcond=None)
    resid = dy - x @ beta
    s2 = float(resid @ resid) / (len(dy) - 2)
    se = math.sqrt(s2 * np.linalg.inv(x.T @ x)[1, 1])
    return float(beta[1] / se) if se > 0 else math.inf


def half_life(y):
    """-ln2 / lambda with  ds_t = lambda * s_{t-1} + c  (qtmath.half_life_from_series); inf if not reverting."""
    lag = y[:-1]
    if np.var(lag) == 0:
        return math.inf
    lam = float(np.cov(np.diff(y), lag, bias=True)[0, 1] / np.var(lag))
    return -math.log(2.0) / lam if lam < 0 else math.inf


def average_true_range(ctx, length):
    total = 0.0
    for i in range(len(ctx.closes) - length, len(ctx.closes)):
        previous = ctx.closes[i - 1]
        total += max(ctx.highs[i], previous) - min(ctx.lows[i], previous)
    return total / length


def on_bar(ctx):
    p = ctx.params
    window, length = int(p["window"]), int(p["atr"])
    if len(ctx.closes) <= max(window, length):
        return
    y = np.array(ctx.closes[-window:], dtype=float)
    spread = y.std()
    if spread == 0:
        return
    close = y[-1]
    z = (close - y.mean()) / spread
    life = half_life(y)
    side = ctx.position.side if ctx.position else None
    if side is None:
        ctx.state.pop("entered", None)

    if side is not None:
        held = ctx.index - ctx.state.get("entered", ctx.index)
        too_long = math.isfinite(life) and held > float(p["time_stop_hl"]) * life
        back = z >= -float(p["z_exit"]) if side == "long" else z <= float(p["z_exit"])
        if back or too_long:
            ctx.close()
        return

    if not (float(p["min_half_life"]) <= life <= float(p["max_half_life"])) or adf_statistic(y) >= float(p["adf_crit"]):
        return
    distance = float(p["atr_stop"]) * average_true_range(ctx, length)
    if z <= -float(p["z_entry"]):
        ctx.buy(sl=close - distance if distance else None)
    elif z >= float(p["z_entry"]) and p["allow_short"]:
        ctx.sell(sl=close + distance if distance else None)
    else:
        return
    ctx.state["entered"] = ctx.index
