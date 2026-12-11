"""Smart Money V1: liquidity sweep, lalu Break of Structure (BOS), lalu entry.

  Sweep short : high candle menembus high tertinggi `lookback` candle sebelumnya, lalu close kembali di bawahnya.
  BOS short   : dalam `bos_within` candle setelah sweep, close menembus swing low jangka pendek terakhir
                (pivot fractal `pivot` candle kiri-kanan yang terbentuk sebelum sweep).
  Entry       : order market saat candle BOS tutup (terisi di open candle berikutnya).
  Stop        : ujung ekor sweep + buffer (`buffer_atr` x ATR + `buffer_ticks` x `tick`). 1R = entry - stop awal.
  Keluar      : Mode A = tanpa TP, stop digeser ke BE di +1R, ke +1R di +2R, dan seterusnya.
                Mode B = TP tetap di +1R.
  Long        : kebalikannya. Tanpa FVG, order block, equilibrium, atau filter timeframe besar.

Profil dipilih dari simbol dataset (`profile` = "auto") atau ditulis langsung, misalnya "GBPUSD".
Parameter `direction`, `exit_mode`, `risk`, dan `session` yang kosong/0 mengikuti profil.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

PROFILES = {
    # timeframe yang dimaksud, arah, mode keluar, risiko % per trade, sesi
    "XAUUSD": {"timeframe": "M5", "direction": "both", "exit_mode": "A", "risk": 0.5, "session": "none"},
    "BTCUSD": {"timeframe": "H1", "direction": "both", "exit_mode": "A", "risk": 2.0, "session": "none"},
    "US500": {"timeframe": "M15", "direction": "long", "exit_mode": "A", "risk": 1.0, "session": "ny"},
    "US100": {"timeframe": "M15", "direction": "long", "exit_mode": "A", "risk": 1.0, "session": "ny"},
    "GBPUSD": {"timeframe": "M15", "direction": "both", "exit_mode": "B", "risk": 1.0, "session": "london_ny"},
}
ALIASES = {"GOLD": "XAUUSD", "XAU": "XAUUSD", "BTC": "BTCUSD", "SPX": "US500", "SP500": "US500",
           "NAS": "US100", "NDX": "US100", "USTEC": "US100", "GBP": "GBPUSD"}
FALLBACK = {"timeframe": "", "direction": "both", "exit_mode": "A", "risk": 1.0, "session": "none"}

PARAMS = {"profile": "auto", "lookback": 20, "bos_within": 10, "pivot": 2, "atr": 14,
          "buffer_atr": 0.1, "buffer_ticks": 0, "tick": 0.01,
          "direction": "", "exit_mode": "", "risk": 0.0, "session": ""}

SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
NEW_YORK, LONDON = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")


def profile_of(ctx):
    name = str(ctx.params["profile"] or "auto").upper()
    if name == "AUTO":
        symbol = ctx.symbol.upper()
        name = next((key for key in PROFILES if symbol.startswith(key)), None)
        name = name or next((full for alias, full in ALIASES.items() if symbol.startswith(alias)), None)
    if name not in PROFILES:
        ctx.warn("Tidak ada profil untuk %s: dipakai dua arah, Mode A, risiko 1%%, tanpa sesi." % (name or ctx.symbol))
        return "-", dict(FALLBACK)
    return name, dict(PROFILES[name])


def settings(ctx):
    """The profile with the overrides of the parameters, worked out once per run."""
    if "settings" not in ctx.state:
        name, chosen = profile_of(ctx)
        for key in ("direction", "exit_mode", "session"):
            if str(ctx.params[key]).strip():
                chosen[key] = str(ctx.params[key]).strip()
        if ctx.params["risk"]:
            chosen["risk"] = float(ctx.params["risk"])
        chosen["exit_mode"] = chosen["exit_mode"].upper()
        if chosen["timeframe"] and chosen["timeframe"] != ctx.timeframe:
            ctx.warn("Profil %s dirancang untuk %s; backtest ini memakai %s." % (name, chosen["timeframe"], ctx.timeframe))
        ctx.state["settings"] = chosen
    return ctx.state["settings"]


def in_session(session, time_ms):
    if session in ("none", ""):
        return True
    moment = datetime.fromtimestamp(time_ms / 1000, timezone.utc)
    minutes = lambda zone: (lambda local: local.hour * 60 + local.minute)(moment.astimezone(zone))
    if session == "ny":
        return 9 * 60 + 30 <= minutes(NEW_YORK) < 16 * 60
    if session == "london_ny":  # London 08:00 sampai New York 17:00
        return 8 * 60 <= minutes(LONDON) < 17 * 60 or 8 * 60 <= minutes(NEW_YORK) < 17 * 60
    raise ValueError("Sesi tidak dikenal: %s (pilih none, ny, atau london_ny)" % session)


def average_true_range(ctx, length):
    highs, lows, closes = ctx.highs, ctx.lows, ctx.closes
    total = 0.0
    for i in range(len(closes) - length, len(closes)):
        total += max(highs[i], closes[i - 1]) - min(lows[i], closes[i - 1])
    return total / length


def swing_before(values, sweep, pivot, lookback, lowest):
    """Latest pivot low (or high) confirmed before the sweep candle; else the extreme of the 5 candles before it."""
    better = (lambda a, b: a < b) if lowest else (lambda a, b: a > b)
    for j in range(sweep - 1 - pivot, max(pivot, sweep - lookback) - 1, -1):
        neighbours = list(values[j - pivot:j]) + list(values[j + 1:j + pivot + 1])
        if all(better(values[j], v) for v in neighbours):
            return float(values[j])
    window = values[max(0, sweep - 5):sweep]
    return float(window.min() if lowest else window.max())


def trail(ctx, position, extreme):
    """Mode A: every +1R reached moves the stop one R further, starting at break-even."""
    sign = 1 if position.side == "long" else -1
    one_r = (position.entry_price - position.initial_sl) * sign
    if one_r <= 0:
        return
    steps = int((extreme - position.entry_price) * sign // one_r)
    if steps >= 1:
        stop = position.entry_price + sign * (steps - 1) * one_r
        if (stop - position.sl) * sign > 0:
            ctx.move_stop(stop)


def on_bar(ctx):
    p, s, state = ctx.params, settings(ctx), ctx.state
    lookback, pivot, within = int(p["lookback"]), int(p["pivot"]), int(p["bos_within"])
    i = ctx.index
    if i < max(lookback, int(p["atr"])):
        return
    highs, lows, closes = ctx.highs, ctx.lows, ctx.closes
    high, low, close = highs[-1], lows[-1], closes[-1]

    position = ctx.position
    if position:
        if state.get("entry") != position.entry_time:  # a new position: start measuring its excursion
            state["entry"], state["extreme"] = position.entry_time, None
        pick = max if position.side == "long" else min
        state["extreme"] = pick(state["extreme"] if state["extreme"] is not None else (high if position.side == "long" else low),
                                high if position.side == "long" else low)
        if s["exit_mode"] == "A":
            trail(ctx, position, state["extreme"])
        state.pop("short", None), state.pop("long", None)
        return

    # liquidity sweeps of the previous `lookback` candles
    top, bottom = highs[-lookback - 1:-1].max(), lows[-lookback - 1:-1].min()
    if high > top and close < top:
        state["short"] = {"at": i, "wick": float(high), "level": swing_before(lows, i, pivot, lookback, True)}
    if low < bottom and close > bottom:
        state["long"] = {"at": i, "wick": float(low), "level": swing_before(highs, i, pivot, lookback, False)}

    for side, sign in (("short", -1), ("long", 1)):
        setup = state.get(side)
        if not setup or setup["at"] == i:
            continue
        if i - setup["at"] > within or (close - setup["wick"]) * sign < 0:  # too late, or closed beyond the wick
            state.pop(side)
            continue
        if (close - setup["level"]) * sign <= 0:  # no break of structure yet
            continue
        state.pop(side)
        if s["direction"] not in ("both", side):
            continue
        if not in_session(s["session"], int(ctx.times[-1]) + SECONDS.get(ctx.timeframe, 0) * 1000):
            continue
        buffer = float(p["buffer_atr"]) * average_true_range(ctx, int(p["atr"])) + float(p["buffer_ticks"]) * float(p["tick"])
        stop = setup["wick"] + sign * -1 * buffer
        order = ctx.buy if side == "long" else ctx.sell
        order(sl=stop, target_r=1.0 if s["exit_mode"] == "B" else None, risk=s["risk"])
        state.pop("short", None), state.pop("long", None)
        break
