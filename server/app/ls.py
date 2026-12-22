"""LS 6 Zona: pengkolan di level bahu kiri (handoff bagian 4-7). Alat bantu gambar, bukan sinyal.

Fungsi murni: masuk candle + garis, keluar kotak + status. Hanya candle yang sudah tutup yang dibaca.
LS bawah dihitung sebagai cerminan LS atas, jadi aturannya hanya ditulis sekali.
"""
import numpy as np

from .aggregate import TIMEFRAMES, aggregate

# Pilihan kita, bukan aturan Daud (handoff bagian 9).
DEFAULTS = {"break_on": "close", "left": 1, "max_len": 50, "tolerance": 0.25, "peak": 0.25, "max_scan": 20000,
            "long": 2.0, "average": 14,  # a long candle: this many times the average range of the candles before it
            "wick_cancels": False}  # handoff: True. Once the pullback exists, a wick through A only means "not confirmed"
ORDER = sorted(TIMEFRAMES, key=TIMEFRAMES.__getitem__, reverse=True)  # W1 ... M1
EMPTY = "belum ada pengkolan di garis ini"


def _mirror(data):
    return dict(data, high=-data["low"], low=-data["high"], close=-data["close"], open=-data["open"])


def _search(high, low, close, level, params, inside=None, every=None, window=None):
    """Upper LS. Without `inside`: the first box to be confirmed. With `inside` = (from index, last break index,
    upper bound, lower bound): the smallest box that lies inside the previous one, with no tolerance to the line.
    `window` = (first, last index): the break must fall there; the pengkolan itself may start earlier."""
    count, left, max_len = len(high), int(params["left"]), int(params["max_len"])
    if count < 4:
        return None
    peaks = np.maximum.accumulate(high).tolist()
    high, low, close = high.tolist(), low.tolist(), close.tolist()
    first, last, upper, lower = inside or (1, window[1] if window else count - 1, None, None)
    tolerance = 0.0 if inside else float(params["tolerance"])
    best = None  # (rank, a, b, i, k)
    for i in range(max(1, first, window[0] - max_len if window else 1), min(count - 2, last - 1)):
        # "First" means confirmed first: ranking by the A candle instead would let a later break replace a box
        # that was already drawn (repaint).
        if inside is None and best is not None and i + 2 >= best[4]:
            break
        a = low[i]
        if any(i - m < 0 or low[i - m] <= a for m in range(1, left + 1)):
            continue
        b, broke = float("-inf"), None
        for k in range(i + 1, min(last + 1, count, i + max_len + 1)):
            if (close[k] if params["break_on"] == "close" else low[k]) < a:
                broke = k
                break
            if low[k] < a and (params["wick_cancels"] or b <= high[i]):  # no pullback yet: A is still moving
                break
            b = max(b, high[k])
            if b >= peaks[i]:
                break
        if broke is None or broke < i + 2 or b <= high[i] or window and broke < window[0]:
            continue
        height = b - a
        if every is not None:  # TTPK: any pengkolan inside the Main Kink that touches the line
            if a <= level <= b and b <= upper and a >= lower and height < upper - lower and peaks[i] >= b + float(params["peak"]) * height:
                every.append((a, b, i, broke))
            continue
        if not a - tolerance * height <= level <= b + tolerance * height:
            continue
        if peaks[i] < b + float(params["peak"]) * height:
            continue
        if inside:
            if b > upper or a < lower or height >= upper - lower:
                continue
            rank = (height, i)
        else:
            rank = (broke, i)
        if best is None or rank < best[0]:
            best = (rank, a, b, i, broke)
    return None if best is None else best[1:]


def find(data, level, direction="up", params=None, inside=None, window=None):
    """The LS box of a line at `level` on candles that start at the line's left end, or None.

    `inside` = (from index, last break index, previous top, previous bottom) asks for the smaller pengkolan."""
    params = dict(DEFAULTS, **(params or {}))
    if direction == "down":
        data, level = _mirror(data), -level
        if inside:
            inside = (inside[0], inside[1], -inside[3], -inside[2])
    found = _search(data["high"], data["low"], data["close"], float(level), params, inside, window=window)
    if found is None:
        return None
    a, b, i, k = found
    top, bottom = (b, a) if direction == "up" else (-a, -b)
    return {"top": float(top), "bottom": float(bottom), "start": int(i), "break": int(k)}


def bands(data, level, direction, inside, params=None):
    """Every small pengkolan inside a box that touches the line at `level`; `inside` as in `find`."""
    params = dict(DEFAULTS, **(params or {}))
    if direction == "down":
        data, level, inside = _mirror(data), -level, (inside[0], inside[1], -inside[3], -inside[2])
    found = []
    _search(data["high"], data["low"], data["close"], float(level), params, inside, found)
    return [{"top": float(b if direction == "up" else -a), "bottom": float(a if direction == "up" else -b),
             "start": int(i), "break": int(k)} for a, b, i, k in found]


def status(data, box, direction="up"):
    """"ignored": a close beyond the box. "touched": price left the box by a whole candle and came back."""
    top, bottom = box["top"], box["bottom"]
    if direction == "down":
        data, top, bottom = _mirror(data), -bottom, -top
    after = box["break"] + 1
    high, close = data["high"][after:], data["close"][after:]
    if np.any(close > top):
        return "ignored"
    gone = np.flatnonzero(high < bottom)
    if len(gone) and np.any(high[gone[0] + 1:] >= bottom):
        return "touched"
    return "untouched"


def closed_candles(base, timeframe, day, step):
    """Candles of `timeframe` whose period is over. `step` is the length (ms) of one base bar."""
    data = aggregate(base, timeframe, *day)
    if not len(base["time"]):
        return data
    seen = int(base["time"][-1]) + step
    keep = int(np.searchsorted(data["end"], seen, side="right"))
    return {key: value[:keep] for key, value in data.items()}


def long_candles(data, since, level, direction, params):
    """Candles from index `since` that fall right through the line (LS bawah: rise) and are far longer than the
    ones before them. The pengkolan it breaks may only show on a lower timeframe."""
    if direction == "down":
        data, level = _mirror(data), -level
    size, average = data["high"] - data["low"], int(params["average"])
    for i in np.flatnonzero((data["open"] > level) & (data["close"] < level)):
        if i >= max(since, 1) and size[i] >= float(params["long"]) * size[max(0, i - average):i].mean():
            yield int(i)


def analyze(base, line, day=("America/New_York", 17), params=None, base_seconds=60, ttpk=False, lookback=None):
    """Boxes of one line {level, time, direction, timeframe}: the main pengkolan (from the line's timeframe down to
    the data's own) followed by the smaller ones inside it, plus the status of the main one.

    `ttpk` (RTM Zones view): every pengkolan inside the main box that touches the line, widest first.
    They may nest.
    The pengkolan broken by a long candle of the line's timeframe goes before a bigger one that forms later.
    `lookback`: do not read further back than this many candles of the line's timeframe."""
    params = dict(DEFAULTS, **(params or {}))
    level, since, direction = float(line["level"]), int(line["time"]), line["direction"]
    lower = [name for name in ORDER[ORDER.index(line["timeframe"]):] if TIMEFRAMES[name] >= base_seconds]
    cache, closed = {}, {}

    def candles(name):
        if name not in closed:
            closed[name] = closed_candles(base, name, day, base_seconds * 1000)
        return closed[name]

    if lookback:
        times = candles(line["timeframe"])["time"]
        if len(times) > lookback:
            since = max(since, int(times[-lookback]))

    def scan(name):
        if name not in cache:
            data = candles(name)
            start = int(np.searchsorted(data["end"], since, side="right"))  # the candle holding the line's left end
            cache[name] = {key: value[start:] for key, value in data.items()}
        return cache[name]

    def between(data, start, end):
        """First and last index of the candles that lie within [start, end]."""
        return (int(np.searchsorted(data["time"], start, side="left")),
                int(np.searchsorted(data["end"], end, side="right")) - 1)

    def hidden(before):
        origin = candles(line["timeframe"])
        for i in long_candles(origin, int(np.searchsorted(origin["end"], since, side="right")), level, direction, params):
            start, end = int(origin["time"][i]), int(origin["end"][i])
            if before is not None and end > before:
                return None
            for position, name in enumerate(lower[1:], 1):
                data = scan(name)
                first, last = between(data, start, end)
                upto = {key: value[:last + 1] for key, value in data.items()}
                found = find(upto, level, direction, params, window=(first, last))
                if found:
                    return position, name, found
        return None

    def box_of(data, found, name):
        return {"timeframe": name, "top": found["top"], "bottom": found["bottom"],
                "time": int(data["time"][found["start"]]), "break_time": int(data["time"][found["break"]]),
                "break_end": int(data["end"][found["break"]])}

    chosen = None
    for position, name in enumerate(lower):
        found = find({key: value[:int(params["max_scan"])] for key, value in scan(name).items()}, level, direction, params)
        if found:
            chosen = position, name, found
            break
    chosen = hidden(int(scan(name)["time"][found["start"]]) if found else None) or chosen
    if chosen is None:
        return {"boxes": [], "status": None, "message": EMPTY}
    position, name, found = chosen
    data = scan(name)

    boxes = [box_of(data, found, name)]
    main = boxes[0]
    result = {"boxes": boxes, "status": status(data, found, direction), "message": None}
    if ttpk:
        small = []
        for name in lower[position + 1:]:
            data = scan(name)
            first, last = between(data, main["time"], main["break_end"])
            inside = (first, last, main["top"], main["bottom"])
            small += [box_of(data, found, name) for found in bands(data, level, direction, inside, params)]
        distinct = {}  # the same prices on two timeframes: keep the higher timeframe
        for band in small:
            distinct.setdefault((band["top"], band["bottom"]), band)
        boxes += sorted(distinct.values(), key=lambda b: b["bottom"] - b["top"])
        return result
    for name in lower[position + 1:]:
        data = scan(name)
        first, last = between(data, main["time"], main["break_end"])
        smaller = find(data, level, direction, params, (first, last, boxes[-1]["top"], boxes[-1]["bottom"]))
        if smaller:
            boxes.append(box_of(data, smaller, name))
    return result
