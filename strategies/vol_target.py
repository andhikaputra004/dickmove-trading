"""Volatility targeting (Moreira & Muir 2017), dari RitOnchain/awesome-claude-trading.

Selalu long; bobot = target_vol / volatilitas (EWMA span 20 hari), maks max_weight (1.5x).
Bobot hanya diubah bila bergeser lebih dari `band` (mis. 0.2 = 20%). Aslinya untuk indeks saham (SPY);
di forex "selalu long" adalah taruhan arah, jadi bandingkan dengan buy & hold aset yang sama.
"""
import math

import numpy as np

PARAMS = {"target_vol": 0.15, "vol_span": 20, "max_weight": 1.5, "band": 0.2, "side": "long"}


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
    span, closes = int(p["vol_span"]), ctx.closes
    if len(closes) <= 5 * span:
        return
    vol = ewm_vol(closes, span)
    if vol <= 0:
        return
    weight = round(min(float(p["max_weight"]), float(p["target_vol"]) / vol), 3)
    last = ctx.state.get("weight")
    if last and abs(abs(weight) - abs(last)) <= float(p["band"]) * abs(last):
        return
    send(ctx, weight if p["side"] == "long" else -weight)
