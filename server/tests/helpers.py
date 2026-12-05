import json
from datetime import datetime, timezone


def ms(text):
    """'2024-01-02 10:05' (UTC) -> epoch milliseconds."""
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp() * 1000)


def csv(rows, header="time,open,high,low,close,volume"):
    return "\n".join([header] + [",".join(str(v) for v in r) for r in rows]) + "\n"


def upload(client, text, symbol="XAUUSD", **form):
    data = {"symbol": symbol}
    for key, value in form.items():
        data[key] = json.dumps(value) if isinstance(value, dict) else value
    return client.post("/api/datasets", data=data, files={"file": ("data.csv", text, "text/csv")})


def candles(client, dataset_id, **params):
    response = client.get("/api/datasets/%s/candles" % dataset_id, params=params)
    assert response.status_code == 200, response.text
    return response.json()["candles"]
