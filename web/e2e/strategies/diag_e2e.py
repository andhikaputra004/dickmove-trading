PARAMS = {"every": 7}


def on_bar(ctx):
    if ctx.position is None and ctx.index % ctx.params["every"] == 0:
        close = float(ctx.closes[-1])
        if (ctx.index // 7) % 3 == 0:
            ctx.sell(sl=close + 3.0, tp=close - 2.0)
        else:
            ctx.buy(sl=close - 3.0, tp=close + 2.0)
