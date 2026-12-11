"""Time-series momentum (Moskowitz, Ooi & Pedersen 2012), dari RitOnchain/awesome-claude-trading.

Tiap akhir bulan: return 12 bulan (252 candle) positif -> long, negatif -> short (atau cash bila long_only).
Besar posisi = target_vol / volatilitas tahunan (EWMA span 60 hari), maksimal 1x equity.
Jalankan di D1. Ukuran posisi memakai bobot (notional / equity), jadi isi "Ukuran kontrak" yang benar.
Aslinya rata-rata dari 10 aset; di sini satu aset per backtest.
"""
import math
from datetime import datetime, timedelta, timezone

import numpy as np

PARAMS = {"lookback": 252, "target_vol": 0.10, "vol_span": 60, "max_weight": 1.0, "long_only": False}


def trading_day(ms):
    """Tanggal dagang candle D1 (candle dibuka 17:00 New York, malam sebelumnya)."""
    return (datetime.fromtimestamp(ms / 1000, timezone.utc) + timedelta(hours=12)).date()


def next_weekday(day):
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def month_end(ctx):
    """True di candle terakhir tiap bulan (atau candle pertama bulan baru bila akhir bulan terlewat)."""
    day = trading_day(int(ctx.times[-1]))
    key = (day.year, day.month)
    if next_weekday(day).month != day.month:
        nxt = next_weekday(day)
        ctx.state["done"] = (nxt.year, nxt.month)
        return True
    if ctx.state.get("done") not in (None, key):
        ctx.state["done"] = key
        return True
    return False


def ewm_vol(closes, span, days=252):
    rets = closes[-5 * span - 1:]
    rets = rets[1:] / rets[:-1] - 1
    weights = (1 - 2 / (span + 1)) ** np.arange(len(rets))[::-1]
    mean = np.sum(weights * rets) / weights.sum()
    return math.sqrt(np.sum(weights * (rets - mean) ** 2) / weights.sum() * days)


def send(ctx, weight):
    if ctx.state.get("weight") == weight:
        return
    ctx.state["weight"] = weight
    if weight > 0:
        ctx.buy(weight=weight)
    elif weight < 0:
        ctx.sell(weight=-weight)
    else:
        ctx.close()


def on_bar(ctx):
    p = ctx.params
    if ctx.timeframe and ctx.timeframe != "D1":
        ctx.warn("Strategi ini dibuat untuk D1.")
    lookback = int(p["lookback"])
    closes = ctx.closes
    if len(closes) <= max(lookback, 5 * int(p["vol_span"])) or not month_end(ctx):
        return
    signal = 1.0 if closes[-1] > closes[-1 - lookback] else -1.0
    if p["long_only"] and signal < 0:
        signal = 0.0
    vol = ewm_vol(closes, int(p["vol_span"]))
    weight = signal * min(float(p["max_weight"]), float(p["target_vol"]) / vol) if vol > 0 else 0.0
    send(ctx, round(weight, 3))
