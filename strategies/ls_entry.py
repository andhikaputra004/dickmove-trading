"""Uji entry di LS (6 Zona). Aturan entry, SL dan TP di sini ASUMSI untuk backtest, BUKAN materi Daud.

Bahu kiri  : di indikator dipilih manual. Di backtest diganti swing otomatis: high (atau low) yang lebih ekstrem
             dari `swing` candle di kiri dan kanannya. Ini pengganti kasar dari penilaian trader.
Kotak LS   : app/ls.py (handoff bagian 4), di timeframe backtest saja (tanpa turun timeframe).
Entry      : limit di tepi kotak yang pertama disentuh saat harga kembali (LS atas = sell, LS bawah = buy).
Stop       : di seberang kotak + `sl_buffer` x tinggi kotak.
Target     : `rr` x risiko. Order hangus setelah `expiry` candle. Satu order / posisi pada satu waktu.
"""
import numpy as np

from app import ls

PARAMS = {"swing": 5, "line_age": 200, "rr": 2.0, "sl_buffer": 0.1, "expiry": 50, "risk": 1.0, "direction": "both"}


def on_bar(ctx):
    p, lines, i = ctx.params, ctx.state.setdefault("lines", []), ctx.index
    swing = int(p["swing"])
    if i < 2 * swing:
        return
    data = {"high": ctx.highs, "low": ctx.lows, "close": ctx.closes, "open": ctx.opens}

    at = i - swing  # the newest candle whose swing is confirmed by now
    for side, series, extreme in (("up", data["high"], np.max), ("down", data["low"], np.min)):
        window = series[at - swing:i + 1]
        if series[at] == extreme(window) and p["direction"] in ("both", side):
            lines.append((side, at, float(series[at])))

    signal, keep = None, []
    for side, start, level in lines:
        if i - start > int(p["line_age"]):
            continue
        box = ls.find({key: value[start:] for key, value in data.items()}, level, side)
        if box is None:
            keep.append((side, start, level))
        elif box["break"] == i - start:  # confirmed on this very candle; older boxes were already offered
            signal = (side, box)
    lines[:] = keep

    if signal is None or ctx.position:
        return
    side, box = signal
    height = box["top"] - box["bottom"]
    near, far, sign = (box["bottom"], box["top"], -1) if side == "up" else (box["top"], box["bottom"], 1)
    stop = far - sign * float(p["sl_buffer"]) * height
    place = ctx.buy_limit if side == "down" else ctx.sell_limit
    place(near, sl=stop, target_r=float(p["rr"]), risk=float(p["risk"]), expires_bars=int(p["expiry"]))
