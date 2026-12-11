"""Efek pergantian bulan (Ariel 1987; Lakonishok & Smidt 1988), dari RitOnchain/awesome-claude-trading.

Long 1x equity hanya pada hari dagang terakhir bulan ini sampai hari dagang ke-3 bulan berikutnya
(masuk di close hari kedua terakhir, keluar di close hari ke-`days_after`). Selain itu cash.
Aslinya untuk indeks saham. Jalankan di D1.
"""
from datetime import datetime, timedelta, timezone


PARAMS = {"days_after": 3, "weight": 1.0}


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
    day = trading_day(int(ctx.times[-1]))
    key = (day.year, day.month)
    if ctx.state.get("month") != key:
        ctx.state["month"], ctx.state["day_no"] = key, 0
    ctx.state["day_no"] += 1
    tomorrow = next_weekday(day)
    second_last = next_weekday(tomorrow).month != tomorrow.month and tomorrow.month == day.month
    last = tomorrow.month != day.month
    if second_last or last:
        send(ctx, float(p["weight"]))
    elif ctx.state["day_no"] >= int(p["days_after"]):
        send(ctx, 0.0)
