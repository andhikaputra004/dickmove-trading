"""Contoh strategi: persilangan dua moving average.

Antarmuka strategi (lihat README):
  on_bar(ctx) dipanggil sekali setiap candle TUTUP. Order terisi di open candle berikutnya.
  ctx.times/opens/highs/lows/closes/volumes : array numpy, hanya sampai candle ini
  ctx.position : None atau objek (side, lots, entry_price, sl, tp)
  ctx.buy(sl=None, tp=None), ctx.sell(sl=None, tp=None), ctx.close()
  ctx.params, ctx.state (dict bebas), ctx.index, ctx.equity
"""

PARAMS = {"fast": 20, "slow": 50, "stop_distance": 0.0, "reward_ratio": 2.0, "allow_short": True}


def on_bar(ctx):
    p = ctx.params
    fast, slow = int(p["fast"]), int(p["slow"])
    closes = ctx.closes
    if len(closes) <= slow:
        return
    before = closes[-fast - 1:-1].mean() - closes[-slow - 1:-1].mean()
    now = closes[-fast:].mean() - closes[-slow:].mean()
    up = before <= 0 < now
    down = before >= 0 > now
    if not (up or down):
        return

    distance, ratio, price = p["stop_distance"], p["reward_ratio"], closes[-1]
    sign = 1 if up else -1
    stop = price - sign * distance if distance else None
    target = price + sign * distance * ratio if distance and ratio else None
    if up:
        ctx.buy(sl=stop, tp=target)
    elif p["allow_short"]:
        ctx.sell(sl=stop, tp=target)
    else:
        ctx.close()
