"""Donchian channel breakout, gaya Turtle (trend following).

  Long  : close menembus high tertinggi `entry` candle sebelumnya. Stop = close - atr_stop x ATR.
  Short : kebalikannya.
  Exit  : close menembus channel `exit` candle sebelumnya ke arah berlawanan, atau kena stop.

Berbeda dari Turtle asli: sinyal dinilai saat candle tutup (terisi di open berikutnya) dan tanpa pyramiding.
Isi "Risiko per trade %" di backtest agar ukuran posisi mengikuti jarak stop.
"""

PARAMS = {"entry": 20, "exit": 10, "atr": 20, "atr_stop": 2.0, "allow_short": True}


def average_true_range(ctx, length):
    total = 0.0
    for i in range(len(ctx.closes) - length, len(ctx.closes)):
        previous = ctx.closes[i - 1]
        total += max(ctx.highs[i], previous) - min(ctx.lows[i], previous)
    return total / length


def on_bar(ctx):
    p = ctx.params
    entry, leave, length = int(p["entry"]), int(p["exit"]), int(p["atr"])
    if len(ctx.closes) <= max(entry, leave, length):
        return
    close = ctx.closes[-1]
    up = close > ctx.highs[-entry - 1:-1].max()
    down = close < ctx.lows[-entry - 1:-1].min()
    side = ctx.position.side if ctx.position else None

    if (up and side != "long") or (down and side != "short" and p["allow_short"]):
        distance = p["atr_stop"] * average_true_range(ctx, length)
        if up:
            ctx.buy(sl=close - distance if distance else None)
        else:
            ctx.sell(sl=close + distance if distance else None)
    elif side == "long" and close < ctx.lows[-leave - 1:-1].min():
        ctx.close()
    elif side == "short" and close > ctx.highs[-leave - 1:-1].max():
        ctx.close()
