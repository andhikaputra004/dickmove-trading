"""Trend following dengan moving average + ukuran menurut volatilitas ("crypto trend following",
Liu & Tsyvinski 2021), dari RitOnchain/awesome-claude-trading.

Tiap hari: harga di atas MA 50 hari -> long dengan bobot target_vol / volatilitas (EWMA span 30), maks 1x;
di bawahnya -> cash. Bobot hanya diubah bila bergeser lebih dari `band` (mis. 0.2 = 20%) agar biaya tidak
habis untuk penyesuaian kecil. Aslinya untuk BTC/ETH (target 40%, 365 hari); di sini dipakai di forex/emas.
"""
import math

import numpy as np

PARAMS = {"ma": 50, "target_vol": 0.40, "vol_span": 30, "max_weight": 1.0, "band": 0.2, "year_days": 252}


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
    ma, span, closes = int(p["ma"]), int(p["vol_span"]), ctx.closes
    if len(closes) <= max(ma, 5 * span):
        return
    vol = ewm_vol(closes, span, int(p["year_days"]))
    weight = 0.0
    if closes[-1] > closes[-ma:].mean() and vol > 0:
        weight = round(min(float(p["max_weight"]), float(p["target_vol"]) / vol), 3)
    last = ctx.state.get("weight")
    if last and weight and abs(weight - last) <= float(p["band"]) * last:
        return
    send(ctx, weight)
