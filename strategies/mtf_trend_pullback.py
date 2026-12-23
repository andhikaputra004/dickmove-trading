"""Trend pullback multi-timeframe (MTF) bebas look-ahead.

Arah tren diambil hanya dari candle timeframe tinggi (HTF) yang sudah benar-benar tutup melalui `ctx.tf(ctx.params["htf"])`:
- Tren naik jika MA cepat HTF > MA lambat HTF; tren turun jika MA cepat HTF < MA lambat HTF.
- Pada timeframe aktif, entry dilakukan saat harga pullback menyentuh/melewati MA pullback pada candle sebelumnya lalu
  kembali menutup searah tren HTF. Stop-loss berbasis ATR dan target berbasis kelipatan R (`target_r`).
- Posisi ditutup bila arah tren HTF berbalik.
"""
import numpy as np

PARAMS = {
    "htf": "H4",
    "htf_fast": 5,
    "htf_slow": 20,
    "pullback": 10,
    "atr": 14,
    "atr_stop": 2.0,
    "target_r": 2.0,
    "allow_short": True,
}


def _atr(highs, lows, closes, period):
    """Rata-rata true range dari `period` candle tertutup terakhir."""
    prev = closes[-period - 1:-1]
    h, l = highs[-period:], lows[-period:]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    return float(tr.mean())


def on_bar(ctx):
    p = ctx.params
    htf = ctx.tf(str(p["htf"]))

    htf_fast = max(1, int(p["htf_fast"]))
    htf_slow = max(htf_fast + 1, int(p["htf_slow"]))
    pullback = max(2, int(p["pullback"]))
    atr_period = max(2, int(p["atr"]))
    atr_stop = float(p["atr_stop"])
    target_r = float(p["target_r"]) if float(p["target_r"]) > 0 else None

    if len(htf) < htf_slow:
        if ctx.logging:
            ctx.note("warmup_htf", htf)
        return
    closes = ctx.closes
    if len(closes) < max(pullback + 1, atr_period + 1):
        if ctx.logging:
            ctx.note("warmup_active", htf)
        return

    htf_closes = htf.closes
    fast_ma = float(htf_closes[-htf_fast:].mean())
    slow_ma = float(htf_closes[-htf_slow:].mean())
    trend = 1 if fast_ma > slow_ma else (-1 if fast_ma < slow_ma else 0)

    position = ctx.position
    if position is not None:
        closing = (position.side == "long" and trend <= 0) or (position.side == "short" and trend >= 0)
        if closing:
            ctx.close()
        if ctx.logging:
            ctx.note("close_requested" if closing else "position_hold", htf, htf_slow, trend, fast_ma, slow_ma)
        return

    ma_now = float(closes[-pullback:].mean())
    ma_prev = float(closes[-pullback - 1:-1].mean())
    price = float(closes[-1])
    prev_price = float(closes[-2])
    volatility = _atr(ctx.highs, ctx.lows, closes, atr_period)

    if trend == 1 and prev_price <= ma_prev and price > ma_now:
        sl = price - atr_stop * volatility if atr_stop > 0 and volatility > 0 else None
        ctx.buy(sl=sl, target_r=target_r if sl is not None else None)
        if ctx.logging:
            ctx.note("signal", htf, htf_slow, trend, fast_ma, slow_ma, ma_prev, ma_now, prev_price, price, volatility)
    elif trend == -1 and p["allow_short"] and prev_price >= ma_prev and price < ma_now:
        sl = price + atr_stop * volatility if atr_stop > 0 and volatility > 0 else None
        ctx.sell(sl=sl, target_r=target_r if sl is not None else None)
        if ctx.logging:
            ctx.note("signal", htf, htf_slow, trend, fast_ma, slow_ma, ma_prev, ma_now, prev_price, price, volatility)
    elif ctx.logging:
        if trend == 0:
            reason = "trend_neutral"
        elif trend == -1 and not p["allow_short"]:
            reason = "short_disabled"
        elif (prev_price <= ma_prev) if trend == 1 else (prev_price >= ma_prev):
            reason = "no_reclaim"
        else:
            reason = "no_touch"
        ctx.note(reason, htf, htf_slow, trend, fast_ma, slow_ma, ma_prev, ma_now, prev_price, price, volatility)
