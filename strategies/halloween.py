"""Efek Halloween / "Sell in May" (Bouman & Jacobsen 2002), dari RitOnchain/awesome-claude-trading.

Long 1x equity 1 November sampai 30 April; cash 1 Mei sampai 31 Oktober. Aslinya untuk saham.
Jalankan di D1.
"""
from datetime import datetime, timedelta, timezone


PARAMS = {"weight": 1.0, "months": "11,12,1,2,3,4"}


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
    months = {int(m) for m in str(p["months"]).split(",") if m.strip()}
    tomorrow = next_weekday(trading_day(int(ctx.times[-1])))
    send(ctx, float(p["weight"]) if tomorrow.month in months else 0.0)
