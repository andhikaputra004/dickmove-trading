"""Filter tren 10 bulan (Faber 2007, "GTAA"), dari RitOnchain/awesome-claude-trading.

Tiap akhir bulan: harga di atas rata-rata 210 hari (~10 bulan) -> long 1x equity; di bawahnya -> cash.
Jalankan di D1. Aslinya lima kelas aset masing-masing 20%; di sini satu aset per backtest.
"""
from datetime import datetime, timedelta, timezone


PARAMS = {"ma": 210, "weight": 1.0, "allow_short": False}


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
    ma, closes = int(p["ma"]), ctx.closes
    if len(closes) < ma or not month_end(ctx):
        return
    above = closes[-1] > closes[-ma:].mean()
    weight = float(p["weight"]) if above else (-float(p["weight"]) if p["allow_short"] else 0.0)
    send(ctx, weight)
