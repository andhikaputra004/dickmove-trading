from helpers import csv, upload

SCRIPTED = '''
PARAMS = {"side": "buy", "enter_at": 0, "close_at": -1, "sl": 0.0, "tp": 0.0}


def on_bar(ctx):
    p = ctx.params
    if ctx.index == p["enter_at"]:
        getattr(ctx, p["side"])(sl=p["sl"] or None, tp=p["tp"] or None)
    if ctx.index == p["close_at"]:
        ctx.close()
'''


def minute_rows(quads):
    """[(open, high, low, close)] -> M1 rows starting 2024-01-02 10:00."""
    return [("2024-01-02 %02d:%02d" % (10 + i // 60, i % 60),) + tuple(q) + (1,) for i, q in enumerate(quads)]


def flat(*opens):
    return [(o, o, o, o) for o in opens]


def load(client, quads, symbol="XAUUSD"):
    response = upload(client, csv(minute_rows(quads)), symbol=symbol)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def write(dirs, name, text, folder="strategies"):
    (dirs / folder / ("%s.py" % name)).write_text(text)


def backtest(client, dataset, strategy="scripted", timeframe="M1", params=None, config=None, **extra):
    body = {"dataset_id": dataset, "strategy": strategy, "timeframe": timeframe,
            "params": params or {}, "config": config or {}}
    body.update(extra)
    return client.post("/api/backtests", json=body)


def run(client, dataset, **kwargs):
    response = backtest(client, dataset, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()
