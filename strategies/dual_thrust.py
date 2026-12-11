"""Dual Thrust, port dari je-suis-tm/quant-trading ("Dual Thrust backtest.py").

  Sesi    : 08:00-17:00 waktu London. Tiap sesi dicatat open, high, low, close-nya.
  Range   : dari `days` sesi sebelumnya: max(HH - LC, HC - LL)
            (HH/LL = high/low tertinggi/terendah, HC/LC = close tertinggi/terendah).
  Batas   : atas = open sesi + k x range, bawah = open sesi - (1 - k) x range.
  Entry   : close di atas batas atas -> buy, di bawah batas bawah -> sell. Posisi bisa berbalik dalam sesi.
  Keluar  : semua posisi ditutup pada 17:00 London.

Perbedaan dari aslinya: aslinya menghitung range dengan rolling yang ikut memakai high/low hari itu sendiri
(melihat masa depan); di sini hanya sesi-sesi sebelumnya. Aslinya tanpa stop; di sini batas seberang dipakai
sebagai stop (di situ aslinya membalik posisi), supaya ukuran posisi bisa memakai risiko `risk` % per trade.
Jalankan di M1-H1 (disarankan M5).
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

PARAMS = {"days": 5, "k": 0.5, "risk": 1.0, "allow_short": True}

LONDON = ZoneInfo("Europe/London")
SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
OPEN, CLOSE = 8 * 60, 17 * 60


def london(ms):
    """-> (London date, minute of the day)."""
    local = datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone(LONDON)
    return local.date(), local.hour * 60 + local.minute


def trading_range(sessions):
    highest = max(s["high"] for s in sessions)
    lowest = min(s["low"] for s in sessions)
    closes = [s["close"] for s in sessions]
    return max(highest - min(closes), max(closes) - lowest)


def on_bar(ctx):
    p = ctx.params
    step = SECONDS.get(ctx.timeframe, 0) * 1000
    if not step or step > 3600_000:
        ctx.warn("Dual Thrust butuh timeframe M1 sampai H1; backtest ini memakai %s." % ctx.timeframe)
        return
    state = ctx.state
    sessions = state.setdefault("sessions", [])
    bar = int(ctx.times[-1])
    day, minute = london(bar)
    _, close_minute = london(bar + step)
    in_session = OPEN <= minute < CLOSE

    current = state.get("current")
    if current is not None and (current["day"] != day or not in_session):
        sessions.append(current)  # the session has ended
        del sessions[:-int(p["days"])]
        state["current"] = current = None

    if in_session:
        high, low, close = float(ctx.highs[-1]), float(ctx.lows[-1]), float(ctx.closes[-1])
        if current is None:
            current = state["current"] = {"day": day, "open": float(ctx.opens[-1]), "high": high, "low": low,
                                          "close": close, "upper": None, "lower": None}
            days = int(p["days"])
            if len(sessions) >= days:
                width = trading_range(sessions[-days:])
                k = float(p["k"])
                current["upper"] = current["open"] + k * width
                current["lower"] = current["open"] - (1 - k) * width
        else:
            current["high"], current["low"] = max(current["high"], high), min(current["low"], low)
            current["close"] = close

    # Close whatever is open at 17:00 London.
    if ctx.position is not None and (close_minute >= CLOSE or close_minute < OPEN):
        ctx.close()
        return
    if current is None or current["upper"] is None or close_minute >= CLOSE:
        return

    close = float(ctx.closes[-1])
    side = ctx.position.side if ctx.position else None
    risk = float(p["risk"]) or None
    if close > current["upper"] and side != "long":
        ctx.buy(sl=current["lower"], risk=risk)
    elif close < current["lower"] and side != "short" and p["allow_short"]:
        ctx.sell(sl=current["upper"], risk=risk)
