"""Reversal jangka pendek (Jegadeesh 1990; Lehmann 1990), dari RitOnchain/awesome-claude-trading.

Aslinya lintas saham: beli yang paling turun minggu lalu, short yang paling naik. Di sini versi satu aset:
tiap candle terakhir minggu, short bila naik selama `lookback` candle terakhir, long bila turun, 1x equity.
Jalankan di D1.
"""
from datetime import datetime, timedelta, timezone


PARAMS = {"lookback": 5, "weight": 1.0}


def trading_day(ms):
    """Tanggal dagang candle D1 (candle dibuka 17:00 New York, malam sebelumnya)."""
    return (datetime.fromtimestamp(ms / 1000, timezone.utc) + timedelta(hours=12)).date()


def next_weekday(day):
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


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
    lookback, closes = int(p["lookback"]), ctx.closes
    day = trading_day(int(ctx.times[-1]))
    if len(closes) <= lookback or next_weekday(day) - day == timedelta(days=1):
        return
    move = closes[-1] / closes[-1 - lookback] - 1
    send(ctx, -float(p["weight"]) if move > 0 else float(p["weight"]))
