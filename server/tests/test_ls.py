"""Uji LS 6 Zona: daftar uji bagian 8 handoff, terhadap logika murni di app/ls.py."""
import numpy as np
import pytest

from app import ls

HOUR = 3_600_000


def bars(rows, step=HOUR, start=0):
    """rows of (high, low, close) -> bars; open is the close before."""
    high, low, close = (np.array(column, dtype=float) for column in zip(*rows))
    return {"time": start + np.arange(len(rows), dtype=np.int64) * step, "high": high, "low": low, "close": close,
            "open": np.r_[close[:1], close[:-1]],
            "volume": np.ones(len(rows))}


def mirror(data):
    return dict(data, high=-data["low"], low=-data["high"], close=-data["close"], open=-data["open"])


# bahu kiri 100, puncak 112, titik A (low 99), pullback B (102), break (close 97)
SHAPE = [(100, 96, 99), (98, 95, 96), (105, 96, 104), (112, 104, 110), (110, 101, 102), (101, 99, 100),
         (101, 99.5, 100.5), (102, 100, 101), (100, 96, 97), (98, 94, 95)]


def test_satu_kotak_di_level_bahu_kiri_setelah_puncak():
    box = ls.find(bars(SHAPE), 100, "up")
    assert (box["bottom"], box["top"], box["start"], box["break"]) == (99, 102, 5, 8)


def test_ls_bawah_adalah_cerminan_persis():
    up = ls.find(bars(SHAPE), 100, "up")
    down = ls.find(mirror(bars(SHAPE)), -100, "down")
    assert (down["top"], down["bottom"], down["start"], down["break"]) == (-up["bottom"], -up["top"], 5, 8)


def test_kotak_belum_ada_sebelum_close_menembus_a():
    assert ls.find(bars(SHAPE[:8]), 100, "up") is None


def test_ekor_menembus_a_tidak_membatalkan_menunggu_close():
    rows = SHAPE[:8] + [(100, 98, 99.5), (100, 96, 97)]  # ekor di bawah 99 dengan close di atasnya, lalu close di bawah
    assert ls.find(bars(rows[:9]), 100, "up") is None
    box = ls.find(bars(rows), 100, "up")
    assert (box["bottom"], box["top"], box["break"]) == (99, 102, 9)
    handoff = ls.find(bars(rows), 100, "up", {"wick_cancels": True})  # aturan asli handoff bagian 4
    assert handoff is None or handoff["bottom"] != 99


def test_contoh_koreksi_eurusd_h4_juni_2017():
    """Koreksi pengguna: zona di pengkolan pertama setelah low baru, bukan di belokan sesudah ekor 23 Juni 05:00."""
    rows = [(1.11998, 1.11664, 1.11969), (1.11586, 1.11451, 1.11556), (1.11536, 1.11191, 1.11246),
            (1.11690, 1.11448, 1.11684), (1.11712, 1.11604, 1.11632), (1.11717, 1.11624, 1.11710),
            (1.11779, 1.11546, 1.11681), (1.11744, 1.11570, 1.11610), (1.11641, 1.11454, 1.11556),
            (1.11575, 1.11395, 1.11513), (1.11536, 1.11454, 1.11495), (1.11640, 1.11470, 1.11617),
            (1.11879, 1.11619, 1.11716), (1.11802, 1.11618, 1.11761), (1.12088, 1.11752, 1.11971)]
    box = ls.find(bars(rows), 1.11664, "down")
    assert (box["bottom"], box["top"]) == (1.11395, 1.11779)


def test_break_dengan_wick_bila_diminta():
    rows = SHAPE[:8] + [(100, 98, 99.5)]
    assert ls.find(bars(rows), 100, "up", {"break_on": "wick"})["bottom"] == 99


def test_level_jauh_dari_kotak_tidak_dipakai():
    assert ls.find(bars(SHAPE), 110, "up") is None


def test_puncak_harus_cukup_jauh():
    assert ls.find(bars(SHAPE), 100, "up", {"peak": 5.0}) is None


def random_walk(seed, count=400):
    generator = np.random.default_rng(seed)
    close = 100 + np.cumsum(generator.normal(0, 1, count))
    open_ = np.r_[close[:1], close[:-1]]
    return {"time": np.arange(count, dtype=np.int64) * HOUR, "open": open_, "close": close, "volume": np.ones(count),
            "high": np.maximum(open_, close) + generator.random(count),
            "low": np.minimum(open_, close) - generator.random(count)}


def cut(data, count):
    return {key: value[:count] for key, value in data.items()}


def test_tidak_repaint_dan_semua_kotak_memenuhi_syarat():
    found = 0
    for seed in range(1500):
        data = random_walk(seed)
        level = float(data["high"][:40].max())
        box = ls.find(data, level, "up")
        if box is None:
            continue
        found += 1
        assert ls.find(cut(data, box["break"] + 1), level, "up") == box, "repaint, seed %d" % seed
        a, b, i, k = box["bottom"], box["top"], box["start"], box["break"]
        height = b - a
        assert a == data["low"][i] and b == data["high"][i + 1:k].max()
        assert data["close"][k] < a and k >= i + 2 and k - i <= 50 and b > data["high"][i]
        assert a - 0.25 * height <= level <= b + 0.25 * height
        assert data["high"][:i + 1].max() >= b + ls.DEFAULTS["peak"] * height
    assert found > 300


# status: dihitung dari candle setelah break

def status_after(extra, direction="up"):
    data = bars(SHAPE + extra)
    if direction == "down":
        data = mirror(data)
    box = ls.find(data, 100 if direction == "up" else -100, direction)
    return ls.status(data, box, direction)


@pytest.mark.parametrize("direction", ["up", "down"])
def test_status(direction):
    assert status_after([], direction) == "untouched"
    assert status_after([(100, 96, 98)], direction) == "touched"  # candle 9 utuh di bawah kotak, lalu masuk lagi
    assert status_after([(100, 96, 98), (104, 99, 103)], direction) == "ignored"


# multi timeframe

def m1_from(rows, minutes=60, seed=1):
    """One hour of M1 bars for every row, keeping each hour's high, low and close."""
    out, previous = [], rows[0][2]
    for high, low, close in rows:
        previous = min(max(previous, low), high)  # the hour keeps its own high and low
        path = np.interp(np.linspace(0, 3, minutes), [0, 1, 2, 3], [previous, high, low, close])
        for k, value in enumerate(path):
            before = path[k - 1] if k else previous
            out.append((max(before, value), min(before, value), value))
        previous = close
    return bars(out, step=60_000)


def test_pengkolan_kecil_di_dalam_kotak_sebelumnya_dan_lebih_kecil():
    checked = 0
    for seed in range(60):
        hourly = random_walk(seed, 150)
        rows = list(zip(hourly["high"], hourly["low"], hourly["close"]))
        base = m1_from(rows)
        line = {"level": float(hourly["high"][:20].max()), "time": 0, "direction": "up", "timeframe": "H1"}
        result = ls.analyze(base, line)
        boxes = result["boxes"]
        for outer, inner in zip(boxes, boxes[1:]):
            checked += 1
            assert outer["bottom"] <= inner["bottom"] and inner["top"] <= outer["top"]
            assert inner["top"] - inner["bottom"] < outer["top"] - outer["bottom"]
            assert boxes[0]["time"] <= inner["time"] and inner["break_time"] <= boxes[0]["break_end"]
    assert checked > 10


def test_turun_timeframe_sampai_ketemu_dan_pesan_bila_kosong():
    base = m1_from(SHAPE)
    result = ls.analyze(base, {"level": 100, "time": 0, "direction": "up", "timeframe": "H4"})
    assert result["boxes"] and result["boxes"][0]["timeframe"] != "H4"
    empty = ls.analyze(base, {"level": 500, "time": 0, "direction": "up", "timeframe": "H4"})
    assert empty["boxes"] == [] and empty["message"] == "belum ada pengkolan di garis ini"


def test_candle_yang_belum_tutup_tidak_dipakai():
    base = m1_from(SHAPE[:9])
    line = {"level": 100, "time": 0, "direction": "up", "timeframe": "H1"}
    assert ls.analyze(base, line)["boxes"][0]["timeframe"] == "H1"
    open_break = ls.analyze(cut(base, len(base["time"]) - 1), line)
    assert not any(box["timeframe"] == "H1" for box in open_break["boxes"])


def test_endpoint_ls(client):
    from helpers import csv, upload, ms
    start = ms("2024-01-02 00:00")
    rows = []
    previous = SHAPE[0][2]
    for index, (high, low, close) in enumerate(SHAPE):
        stamp = np.datetime_as_string(np.datetime64(start + index * HOUR, "ms"), unit="m").replace("T", " ")
        rows.append((stamp, min(max(previous, low), high), high, low, close, 1))
        previous = close
    dataset = upload(client, csv(rows)).json()
    line = {"id": "a", "level": 100, "time": start, "direction": "up", "timeframe": "H1"}
    response = client.post("/api/datasets/%s/ls" % dataset["id"], json={"lines": [line]})
    assert response.status_code == 200, response.text
    result = response.json()["lines"][0]
    assert result["id"] == "a" and result["status"] == "untouched"
    assert (result["boxes"][0]["bottom"], result["boxes"][0]["top"]) == (99, 102)
    until = client.post("/api/datasets/%s/ls" % dataset["id"], json={"lines": [line], "until": start + 7 * HOUR})
    assert until.json()["lines"][0]["boxes"] == []


# RTM Zones: Main Kink + pita TTPK

def test_ttpk_harus_menyentuh_garis_dan_ada_di_dalam_main_kink():
    """Keputusan pengguna: TTPK menyentuh garis bahu kiri. Semuanya digambar, boleh bersarang (gambar resmi RTM Zones)."""
    seen = many = 0
    for seed in range(60):
        hourly = random_walk(seed, 150)
        base = m1_from(list(zip(hourly["high"], hourly["low"], hourly["close"])))
        line = {"level": float(hourly["high"][:20].max()), "time": 0, "direction": "up", "timeframe": "H1"}
        for data, one in ((base, line), (mirror(base), dict(line, level=-line["level"], direction="down"))):
            plain, rtm = ls.analyze(data, one), ls.analyze(data, one, ttpk=True)
            assert bool(plain["boxes"]) == bool(rtm["boxes"])
            if not rtm["boxes"]:
                continue
            main, bands = rtm["boxes"][0], rtm["boxes"][1:]
            assert main == plain["boxes"][0]
            many += len(bands) >= 2
            heights = [band["top"] - band["bottom"] for band in bands]
            assert heights == sorted(heights, reverse=True)  # the last one is the lightest
            assert len({(band["top"], band["bottom"]) for band in bands}) == len(bands)
            for band in bands:
                assert main["bottom"] <= band["bottom"] <= one["level"] <= band["top"] <= main["top"]
                assert band["top"] - band["bottom"] < main["top"] - main["bottom"]
                seen += 1
    assert seen > 5 and many > 5


def test_lookback_memotong_candle_lama():
    base = m1_from(SHAPE + [(98, 94, 95)] * 30)
    line = {"level": 100, "time": 0, "direction": "up", "timeframe": "H1"}
    assert ls.analyze(base, line, lookback=100)["boxes"]
    assert ls.analyze(base, line, lookback=10)["boxes"] == []


# Candle panjang yang menyembunyikan pengkolan di TF kecil

def m1_path(points):
    """M1 bars along straight lines between (minute, price) points."""
    minutes, prices = zip(*points)
    path = np.interp(np.arange(minutes[0], minutes[-1] + 1), minutes, prices)
    start, end = path[:-1], path[1:]
    return {"time": np.arange(len(start), dtype=np.int64) * 60_000, "open": start, "close": end,
            "high": np.maximum(start, end) + 0.02, "low": np.minimum(start, end) - 0.02, "volume": np.ones(len(start))}


# bahu kiri 100, puncak 112, satu candle H1 (menit 300-360) jatuh 111 -> 90 dengan pengkolan 99.5 - 100.5 di dalamnya
LONG = [(0, 98), (30, 100), (60, 96), (180, 97), (240, 108), (290, 112), (300, 111), (325, 99.5), (335, 100.5),
        (359, 90), (480, 88)]
LATER = [(660, 104), (720, 98), (840, 103), (960, 92), (1020, 90)]  # pengkolan besar di garis, belakangan
HIDDEN = {"level": 100.0, "time": 0, "direction": "up", "timeframe": "H1"}


@pytest.mark.parametrize("ttpk", [False, True])
def test_pengkolan_di_dalam_candle_panjang_didahulukan(ttpk):
    before = ls.analyze(m1_path(LONG), HIDDEN, ttpk=ttpk)
    after = ls.analyze(m1_path(LONG + LATER), HIDDEN, ttpk=ttpk)
    assert before["boxes"][0]["timeframe"] == "M1"
    assert after["boxes"][0] == before["boxes"][0]  # pengkolan besar yang belakangan tidak menggantikannya
    assert after["status"] == "ignored"
    down = ls.analyze(mirror(m1_path(LONG + LATER)), dict(HIDDEN, level=-100.0, direction="down"), ttpk=ttpk)
    assert down["boxes"][0]["top"] == pytest.approx(-after["boxes"][0]["bottom"])


def test_candle_biasa_tidak_mengalahkan_pengkolan_tf_besar():
    result = ls.analyze(m1_path(LONG + LATER), HIDDEN, params={"long": 1000})
    assert result["boxes"][0]["time"] > 600 * 60_000


def test_candle_panjang_jauh_dari_awal_garis_tetap_dicari_di_m1():
    calm = [(0, 98), (30, 100), (60, 96)] + [(60 + 60 * i, 96 + i % 2) for i in range(1, 500)]
    shift = calm[-1][0] + 60 - 180
    base = m1_path(calm + [(m + shift, p) for m, p in LONG[3:] + LATER])
    assert len(base["time"]) > ls.DEFAULTS["max_scan"]
    assert ls.analyze(base, HIDDEN, ttpk=True)["boxes"][0]["timeframe"] == "M1"


def test_contoh_koreksi_eurusd_d1_november_2017():
    """Koreksi pengguna: zona = pengkolan yang ditembus candle panjang, walau mulai terbentuk sebelum candle itu."""
    rows = [(0, 1.15888, 1.16065, 1.15862, 1.15961), (4, 1.15958, 1.16005, 1.15936, 1.15962),
            (8, 1.15962, 1.16114, 1.15852, 1.15922), (12, 1.15918, 1.16069, 1.15836, 1.15912),
            (16, 1.15910, 1.16039, 1.15790, 1.15934), (20, 1.15934, 1.15990, 1.15894, 1.15944),
            (24, 1.15959, 1.15977, 1.15856, 1.15938), (28, 1.15938, 1.16052, 1.15910, 1.16032),
            (32, 1.16032, 1.16158, 1.15896, 1.16022), (36, 1.16020, 1.16445, 1.15991, 1.16044),
            (40, 1.16042, 1.16550, 1.16005, 1.16404), (44, 1.16406, 1.16500, 1.16378, 1.16416),
            (48, 1.16384, 1.16545, 1.16384, 1.16460), (52, 1.16458, 1.16496, 1.16412, 1.16458),
            (56, 1.16458, 1.16622, 1.16228, 1.16604), (60, 1.16599, 1.16599, 1.16384, 1.16483),
            (64, 1.16488, 1.16780, 1.16484, 1.16590), (68, 1.16593, 1.16692, 1.16580, 1.16650),
            (120, 1.16585, 1.16657, 1.16448, 1.16503), (124, 1.16500, 1.16604, 1.16490, 1.16584),
            (128, 1.16584, 1.16586, 1.16376, 1.16411), (132, 1.16412, 1.16754, 1.16382, 1.16702),
            (136, 1.16706, 1.16742, 1.16549, 1.16628), (140, 1.16625, 1.16711, 1.16618, 1.16670),
            (144, 1.16685, 1.16764, 1.16614, 1.16703), (148, 1.16702, 1.16766, 1.16664, 1.16739),
            (152, 1.16738, 1.17200, 1.16646, 1.17179), (156, 1.17177, 1.17640, 1.17129, 1.17518),
            (160, 1.17520, 1.17863, 1.17446, 1.17818), (164, 1.17815, 1.18052, 1.17810, 1.17980)]  # (jam, open, high, low, close), candle H4
    # Sesudahnya: pengkolan D1 yang lebih besar (30 November - 27 Desember), disederhanakan satu candle per hari.
    rows += [(rows[-1][0] + 4 + 24 * day, *bar) for day, bar in enumerate([
        (1.17980, 1.19000, 1.17850, 1.18900), (1.18900, 1.19404, 1.18500, 1.18700), (1.18700, 1.18800, 1.17177, 1.17500),
        (1.17500, 1.18900, 1.17400, 1.18800), (1.18800, 1.19600, 1.18700, 1.19500), (1.19500, 1.19700, 1.19300, 1.19600)])]
    hour, open_, high, low, close = (np.array(column) for column in zip(*rows))
    base = {"time": 1510092000000 + hour.astype(np.int64) * HOUR, "open": open_, "high": high, "low": low, "close": close,
            "volume": np.ones(len(rows))}
    line = {"level": 1.16692, "time": 1510092000000, "direction": "down", "timeframe": "D1"}
    main = ls.analyze(base, line, base_seconds=4 * 3600)["boxes"][0]
    assert (main["timeframe"], main["bottom"], main["top"]) == ("H4", 1.16376, 1.16780)


def test_contoh_koreksi_eurusd_d1_september_2017():
    """Koreksi pengguna: zona yang melebar, dari ujung ekor 14 September sampai puncak 20 September."""
    rows = [(1.19108, 1.17942, 1.18558), (1.18932, 1.18306, 1.18691), (1.18896, 1.17284, 1.17734),
            (1.18142, 1.17717, 1.17950), (1.18242, 1.17154, 1.17529), (1.17642, 1.16888, 1.17590),
            (1.17850, 1.17042, 1.17726), (1.18476, 1.17484, 1.18219), (1.18384, 1.17700, 1.17804),
            (1.17928, 1.16873, 1.17350), (1.17790, 1.16813, 1.17676), (1.17902, 1.16622, 1.17242),
            (1.17749, 1.17087, 1.17607), (1.18280, 1.17314, 1.18146), (1.18244, 1.17454, 1.17615),
            (1.18232, 1.17402, 1.18071), (1.18182, 1.17842, 1.18002), (1.19415, 1.17736, 1.19232),
            (1.19839, 1.19171, 1.19786), (1.20705, 1.19461, 1.19718), (1.19845, 1.18810, 1.18842),
            (1.19126, 1.18232, 1.19090), (1.19800, 1.18498, 1.18598), (1.19224, 1.18737, 1.18961),
            (1.19410, 1.18684, 1.19150), (1.19504, 1.19032, 1.19177), (1.20594, 1.19144, 1.20241),
            (1.20928, 1.20150, 1.20353), (1.20297, 1.19480, 1.19538), (1.19782, 1.19264, 1.19666),
            (1.19951, 1.18728, 1.18856), (1.19226, 1.18373, 1.19182), (1.19877, 1.19008, 1.19476),
            (1.19692, 1.19152, 1.19546), (1.20067, 1.19497, 1.19946), (1.20353, 1.18616, 1.18932),
            (1.19538, 1.18660, 1.19420), (1.20044, 1.19366, 1.19478), (1.19363, 1.18318, 1.18480),
            (1.18616, 1.17573, 1.17935), (1.17955, 1.17170, 1.17451)]
    box = ls.find(bars(rows), 1.19108, "up")
    assert (box["bottom"], box["top"]) == (1.18373, 1.20353)
