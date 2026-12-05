"""Contoh indikator: Bollinger Bands.

compute(data, params) menerima DataFrame (time, open, high, low, close, volume) dan
mengembalikan dict {nama_garis: seri sepanjang data}. PANE: "main" (di atas candle) atau "sub".
"""

PARAMS = {"length": 20, "width": 2.0}
PANE = "main"


def compute(data, params):
    window = data["close"].rolling(int(params["length"]))
    basis = window.mean()
    spread = window.std(ddof=0) * params["width"]
    return {"basis": basis, "upper": basis + spread, "lower": basis - spread}
