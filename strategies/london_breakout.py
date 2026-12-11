"""London Breakout, port dari je-suis-tm/quant-trading ("London Breakout backtest.py").

  Range   : high dan low jam terakhir sebelum London buka (07:00-08:00 waktu London).
  Entry   : dalam `window` menit pertama setelah 08:00 London, candle pertama yang close di atas high range -> buy,
            di bawah low range -> sell. Maksimal satu trade per hari. Bila close sudah lebih dari `chase_pct`
            dari batas range, sinyal dianggap terlalu jauh dan dilewati.
  Keluar  : TP dan SL sejauh `chase_pct` / 2 dari close sinyal, atau ditutup pada 17:00 London.

Perbedaan dari aslinya: aslinya memakai harga mid per menit dan zona waktu EST tetap; di sini high/low candle
dan jam London yang mengikuti musim panas. `risky_stop` aslinya 0.01 harga (sekitar 0.7% di GBPUSD), di sini
ditulis sebagai persen harga supaya cocok juga untuk emas. Ukuran posisi: risiko `risk` % per trade (perlu SL).
Jalankan di M1-M30 (disarankan M5).
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

PARAMS = {"window": 30, "chase_pct": 0.7, "risk": 1.0, "allow_short": True}

LONDON = ZoneInfo("Europe/London")
SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
RANGE_START, OPEN, CLOSE = 7 * 60, 8 * 60, 17 * 60


def london(ms):
    """-> (London date, minute of the day)."""
    local = datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone(LONDON)
    return local.date(), local.hour * 60 + local.minute


def on_bar(ctx):
    p = ctx.params
    step = SECONDS.get(ctx.timeframe, 0) * 1000
    if not step or step > 30 * 60_000:
        ctx.warn("London Breakout butuh timeframe M1 sampai M30; backtest ini memakai %s." % ctx.timeframe)
        return
    state = ctx.state
    bar = int(ctx.times[-1])
    day, minute = london(bar)
    _, close_minute = london(bar + step)  # London time when this bar closed

    if state.get("day") != day:
        state.update(day=day, high=None, low=None, traded=False)

    # The hour before London opens builds the range.
    if RANGE_START <= minute < OPEN:
        high, low = float(ctx.highs[-1]), float(ctx.lows[-1])
        state["high"] = high if state["high"] is None else max(state["high"], high)
        state["low"] = low if state["low"] is None else min(state["low"], low)

    # Close whatever is open at 17:00 London.
    if ctx.position is not None and (close_minute >= CLOSE or close_minute < RANGE_START):
        ctx.close()
        return

    window = int(p["window"])
    if state["traded"] or state["high"] is None or ctx.position is not None:
        return
    if not OPEN <= minute < OPEN + window:
        return
    close = float(ctx.closes[-1])
    chase = close * float(p["chase_pct"]) / 100.0
    risk = float(p["risk"]) or None
    # A close too far beyond the range is skipped; a later candle in the window may still trade.
    if state["high"] < close <= state["high"] + chase:
        state["traded"] = True
        ctx.buy(sl=close - chase / 2, tp=close + chase / 2, risk=risk)
    elif state["low"] - chase <= close < state["low"] and p["allow_short"]:
        state["traded"] = True
        ctx.sell(sl=close + chase / 2, tp=close - chase / 2, risk=risk)
