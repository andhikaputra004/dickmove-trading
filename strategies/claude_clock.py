"""Strategi Claude dari kontes "Four AIs, four trading strategies" (Revelio-Trading/ai-trading-contest).

Tiga trade forex menurut jam dan tanggal, tanpa indikator. Jalankan di timeframe M5.

    yen_buy     USDJPY  buy    09:30 -> 09:55 waktu Tokyo   stop 0.5%   hanya hari settlement
    yen_short   USDJPY  short  09:55 -> 10:30 waktu Tokyo   stop 0.5%   hanya hari settlement
    euro_short  EURUSD  short  09:00 -> 13:00 waktu London  stop 1%     Senin-Jumat

Hari settlement: tanggal 5, 10, 15, 20, 25, 30 (tanggal Tokyo), atau Jumat sebelumnya bila jatuh di akhir pekan.
Stop diukur dari close terakhir sebelum entry. Tidak ada TP; posisi ditutup di jam keluar.

Saklar pengaman: tiap trade mencatat hasil "di atas kertas" dari setiap sinyal lampau (open entry ke open keluar,
dikurangi biaya, tanpa stop). Trade hanya diambil bila jumlah N hasil terakhir > 0 (N = 140 untuk trade yen,
500 untuk euro_short). Catatan ini dibangun dari awal rentang backtest, jadi pakai `trade_from` (YYYY-MM-DD)
untuk mulai trading belakangan sambil tetap mengumpulkan riwayat, seperti `--from 2021-01-01` di kontes.

Ukuran posisi meniru kontes: nilai posisi = bobot x 629 x size_times x 10 / gerak harian (bp) persen dari akun.
Di sini diubah menjadi risiko per order = nilai posisi x jarak stop, jadi isi "Ukuran kontrak" 100000 di panel.
Biaya kontes: spread 0.00001 (EURUSD) / 0.001 (USDJPY), komisi 3.5 per lot pulang-pergi.

`trades` = "auto" memilih trade menurut simbol: USDJPY -> yen_buy,yen_short; simbol lain -> euro_short
(di pasangan selain EURUSD ini hanya varian, bukan strategi aslinya). Bisa juga ditulis langsung, misalnya
"euro_short" atau "yen_buy,yen_short". Satu posisi sekaligus, jadi tiap backtest hanya satu simbol.
"""
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# tag, side, clock, entry (h, m), exit (h, m), size weight, daily move in bp (2012-2020), settlement days only
ROWS = {
    "yen_buy": (+1, "Tokyo", (9, 30), (9, 55), 1.0, 8.28, True),
    "yen_short": (-1, "Tokyo", (9, 55), (10, 30), 0.5, 9.89, True),
    "euro_short": (-1, "London", (9, 0), (13, 0), 1.0, 21.98, False),
}

PARAMS = {"trades": "auto", "size_times": 2.26, "safety_switch": True, "trade_from": "",
          "spread": 0.00001, "commission": 3.5}

SIZE = 629.0
STOP_QUICK_PCT, STOP_SLOW_PCT, QUICK_MINUTES = 0.5, 1.0, 65
SWITCH = {False: 500, True: 140}
SETTLEMENT_DATES = (5, 10, 15, 20, 25, 30)
BARS_BEFORE, WARMUP_BARS = 12, 600
MINUTE_MS = 60_000
BAR_MS = 5 * MINUTE_MS
LONDON = ZoneInfo("Europe/London")
TOKYO_OFFSET = 9 * 60


def minute_of(hour_minute):
    return hour_minute[0] * 60 + hour_minute[1]


def length_of(row):
    return minute_of(row[3]) - minute_of(row[2])


def stop_pct(row):
    return STOP_QUICK_PCT if length_of(row) <= QUICK_MINUTES else STOP_SLOW_PCT


def risk_pct(row, size_times):
    """Contest size (percent of the account in position value) turned into percent of the account at risk."""
    notional = row[4] * SIZE * size_times * 10.0 / row[5]
    return notional * stop_pct(row) / 100.0


def setup(ctx):
    if "rows" in ctx.state:
        return ctx.state["rows"]
    p = ctx.params
    names = str(p["trades"] or "auto").strip()
    if names.lower() == "auto":
        names = "yen_buy,yen_short" if ctx.symbol.upper().startswith("USDJPY") else "euro_short"
    rows = {}
    for name in (n.strip() for n in names.split(",") if n.strip()):
        if name not in ROWS:
            raise ValueError("Trade tidak dikenal: %s (pilih yen_buy, yen_short, euro_short)" % name)
        rows[name] = ROWS[name]
    symbol = ctx.symbol.upper()
    if "euro_short" in rows and not symbol.startswith("EURUSD"):
        ctx.warn("euro_short dirancang untuk EURUSD; di %s ini hanya varian." % ctx.symbol)
    if any(r[6] for r in rows.values()) and not symbol.startswith("USDJPY"):
        ctx.warn("Trade yen dirancang untuk USDJPY; di %s ini hanya varian." % ctx.symbol)
    if not symbol.endswith("USD"):
        ctx.warn("Laba/rugi dihitung dalam mata uang kuotasi %s, bukan USD." % symbol[3:6])
    if ctx.timeframe != "M5":
        ctx.warn("Strategi ini dirancang untuk M5; backtest ini memakai %s, jadi tidak ada trade." % ctx.timeframe)
    start = str(p["trade_from"] or "").strip()
    ctx.state["trade_from"] = (int(datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
                               if start else None)
    ctx.state["rows"] = rows
    ctx.state["paper"] = {name: {"results": [], "pending": None} for name in rows}
    return rows


def offsets(ctx, now_ms):
    """Minutes Tokyo and London are ahead of UTC; London is looked up again every hour (summer time)."""
    hour = now_ms // (60 * MINUTE_MS)
    memo = ctx.state.get("clock")
    if memo is None or memo[0] != hour:
        moment = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
        london = int(moment.astimezone(LONDON).utcoffset().total_seconds() // 60)
        memo = (hour, {"Tokyo": TOKYO_OFFSET, "London": london})
        ctx.state["clock"] = memo
    return memo[1]


def wall_clock(now_ms, minutes_ahead):
    """-> (local date, weekday with 0 = Monday, minute of the day)."""
    local = datetime.fromtimestamp(now_ms / 1000, timezone.utc) + timedelta(minutes=minutes_ahead)
    return local.date(), local.weekday(), local.hour * 60 + local.minute


def settlement_day(day):
    if day.day in SETTLEMENT_DATES:
        return True
    return day.weekday() == 4 and any((day + timedelta(days=k)).day in SETTLEMENT_DATES for k in (1, 2))


def is_signal_day(row, weekday, day):
    return weekday <= 4 and (not row[6] or settlement_day(day))


def contiguous(times, end_ms, count):
    """True if the last `count` bars of `times` are exactly the bars just before `end_ms`."""
    if len(times) < count:
        return False
    return all(int(times[-count + k]) == end_ms - BAR_MS * (count - k) for k in range(count))


def lot_size(symbol):
    """Units in one lot: 100 ounces for metals, 100,000 for currencies."""
    return 100.0 if symbol.upper().startswith(("XAU", "XAG")) else 100000.0


def cost_bp(ctx, price):
    """Cost of one whole trade in basis points: the spread once and the round trip commission."""
    p = ctx.params
    commission = float(p["commission"]) / lot_size(ctx.symbol)
    if ctx.symbol.upper().startswith("USD"):
        return float(p["spread"]) / price * 1e4 + commission * 1e4
    return (float(p["spread"]) + commission) / price * 1e4


def update_paper(ctx, rows, ahead):
    """Paper record of the safety switch, one bar at a time: the bar that just closed may end or start a signal."""
    times, opens = ctx.times, ctx.opens
    bar = int(times[-1])
    price = float(opens[-1])
    for name, row in rows.items():
        memo = ctx.state["paper"][name]
        pending = memo["pending"]
        if pending and bar >= pending[1]:
            if math.isfinite(price) and price > 0:
                memo["results"].append(row[0] * 1e4 * math.log(price / pending[0]) - cost_bp(ctx, pending[0]))
            memo["pending"] = None
        day, weekday, minute = wall_clock(bar, ahead[row[1]])
        if minute != minute_of(row[2]) or not is_signal_day(row, weekday, day):
            continue
        if len(times) - 1 < WARMUP_BARS or not contiguous(times[:-1], bar, BARS_BEFORE):
            continue
        if math.isfinite(price) and price > 0:
            memo["pending"] = (price, bar + length_of(row) * MINUTE_MS)


def switched_on(ctx, name, row):
    if not ctx.params["safety_switch"]:
        return True
    results = ctx.state["paper"][name]["results"]
    count = SWITCH[row[6]]
    return len(results) < count or sum(results[-count:]) > 0


def on_bar(ctx):
    rows = setup(ctx)
    if ctx.timeframe != "M5":
        return
    now = int(ctx.times[-1]) + BAR_MS  # the close of the bar that just closed
    ahead = offsets(ctx, now)
    update_paper(ctx, rows, ahead)

    # Which trade the open position belongs to: the one ordered just before it was filled.
    position = ctx.position
    if position is not None and ctx.state.get("position_time") != position.entry_time:
        ctx.state["position_time"] = position.entry_time
        ctx.state["position_tag"] = ctx.state.get("ordered")

    # 1. Exit at the exit time.
    if position is not None:
        row = rows.get(ctx.state.get("position_tag"))
        if row is not None and now >= int(position.entry_time) + length_of(row) * MINUTE_MS:
            ctx.close()

    # 2. Entry at the entry minute (an entry right after an exit reverses or reopens the position).
    trade_from = ctx.state["trade_from"]
    if trade_from is not None and now < trade_from:
        return
    for name, row in rows.items():
        day, weekday, minute = wall_clock(now, ahead[row[1]])
        if minute != minute_of(row[2]) or not is_signal_day(row, weekday, day):
            continue
        if len(ctx.times) < WARMUP_BARS or not contiguous(ctx.times, now, BARS_BEFORE):
            continue
        if not switched_on(ctx, name, row):
            continue
        last = float(ctx.closes[-1])
        if not (math.isfinite(last) and last > 0):
            continue
        distance = last * stop_pct(row) / 100.0
        risk = risk_pct(row, float(ctx.params["size_times"]))
        if row[0] > 0:
            ctx.buy(sl=last - distance, risk=risk)
        else:
            ctx.sell(sl=last + distance, risk=risk)
        ctx.state["ordered"] = name
