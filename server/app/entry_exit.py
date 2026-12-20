"""DIAGNOSIS 04: entry timing and variants, SL/TP efficiency and the gross-to-net cost bridge of a stored run.

Everything is read-only with respect to the run. Entry variants are simulated with the real engine (`run_backtest`) on a
slice of the same data, so spread, slippage, commission, swap and margin behave exactly as in the run itself.
"""
import math
import os

import numpy as np

from . import rust_bridge
from .aggregate import TIMEFRAMES, aggregate
from .backtest import run_backtest
from .control import NO_CONTROL
from .diagnosis import _closed, _with_last
from .validation import finite_safe

VERSION = 1
MAX_TRADES = 300
HORIZON = 100          # candles a variant may run on past the original exit before it is called unresolved
EXPIRY = 6             # candles a limit variant waits for its price
SUPPORTED_EXITS = ("sl", "tp", "signal", "end")
VARIANTS = (("baseline", "market", 0, 0.0), ("delay_1", "market", 1, 0.0), ("delay_2", "market", 2, 0.0),
            ("limit_0.25R", "limit", 0, 0.25), ("limit_0.5R", "limit", 0, 0.5))
MIN_SAMPLE = 10

DEFINITIONS = {
    "exit_efficiency": "gerak terealisasi (exit - entry, searah trade) / MFE harga. Penyebut: MFE dalam harga; trade dengan MFE 0 tidak dihitung.",
    "sl_usage": "MAE / risiko awal (jarak entry ke SL awal). Penyebut: risiko awal; trade tanpa SL tidak dihitung. 1.0 = SL nyaris kena.",
    "tp_reach": "MFE / jarak entry ke TP. Penyebut: jarak entry-TP; trade tanpa TP tidak dihitung. 1.0 = TP tercapai.",
    "unrealized_r": "(MFE - max(gerak terealisasi, 0)) / risiko awal: keuntungan yang sempat terlihat tetapi tidak dipertahankan, dalam R.",
    "bridge": "bruto = jumlah (pnl + costs_total); neto = jumlah pnl; neto = bruto - spread - slippage - komisi - biaya swap. "
              "Spread dan slippage sudah ada di harga isi; mereka dipisahkan dari PnL, tidak dikurangkan dua kali.",
    "variants": "Simulasi lewat mesin pada potongan data yang sama, SL/TP absolut asli dan lot asli. delay_k = entry market k candle lebih lambat; "
                "limit_xR = limit x kali risiko awal lebih baik dari harga isi asli, kedaluwarsa %d candle. not_filled = harga limit tidak tersentuh." % EXPIRY,
}


class MissingCapture(ValueError):
    pass


def enabled() -> bool:
    return os.environ.get("DICKMOVE_DIAG_ENTRYEXIT", "1") != "0"


# ---- K4.2 efficiency

def trade_efficiency(t) -> dict:
    direction = t["direction"]
    move = (t["exit_price"] - t["entry_price"]) * direction
    mfe, mae, risk, tp = t.get("mfe_price"), t.get("mae_price"), t.get("risk_price"), t.get("tp")
    reach = abs(tp - t["entry_price"]) if tp is not None else 0.0
    return {"exit_efficiency": move / mfe if mfe else None,
            "sl_usage": mae / risk if risk and mae is not None else None,
            "tp_reach": mfe / reach if reach and mfe is not None else None,
            "unrealized_r": (mfe - max(move, 0.0)) / risk if risk and mfe is not None else None}


def _stats(values):
    values = [v for v in values if v is not None]
    return {"n": len(values), "mean": math.fsum(values) / len(values) if values else None,
            "median": float(np.median(values)) if values else None}


def efficiency(trades) -> dict:
    native = rust_bridge.get_native("entry_exit")
    if native is not None:
        return native.entry_exit_efficiency(list(trades), DEFINITIONS)
    rows = [(t, trade_efficiency(t)) for t in trades]
    names = ("exit_efficiency", "sl_usage", "tp_reach", "unrealized_r")
    metrics = {name: dict(_stats([m[name] for _, m in rows]), denominator=DEFINITIONS[name]) for name in names}
    outcomes = {key: {name: _stats([m[name] for t, m in rows if (t["pnl"] > 0) == (key == "win")]) for name in names}
                for key in ("win", "loss")}
    return {"trades": len(rows), "n_ambiguous": sum("intrabar_ambiguous" in (t.get("flags") or []) for t in trades),
            "metrics": metrics, "by_outcome": outcomes, "small_sample": len(rows) < MIN_SAMPLE}


# ---- K4.3 bridge

def cost_bridge(run) -> dict:
    trades = run.get("trades") or []
    native = rust_bridge.get_native("entry_exit")
    if native is not None:
        try:
            return native.entry_exit_cost_bridge(list(trades), DEFINITIONS["bridge"])
        except ValueError as err:
            msg = str(err)
            if msg.startswith("MISSING_CAPTURE:"):
                raise MissingCapture(msg[len("MISSING_CAPTURE:"):]) from None
            raise
    if any("costs_total" not in t for t in trades):
        raise MissingCapture("Run ini dibuat sebelum data capture ada (tanpa rincian biaya): jalankan ulang backtest.")
    total = lambda key: math.fsum(float(t[key]) for t in trades)  # noqa: E731
    net, costs = total("pnl"), total("costs_total")
    spread, slippage, commission, swap_cost = total("spread_cost"), total("slippage_cost"), total("commission"), -total("swap")
    gross = net + costs
    return {"trades": len(trades), "gross": gross, "spread": spread, "slippage": slippage, "commission": commission,
            "swap_cost": swap_cost, "costs_total": costs, "net": net,
            "cost_share_pct": 100.0 * costs / gross if gross > 0 else None,
            "reconciliation": round(gross - spread - slippage - commission - swap_cost - net, 6) + 0.0,
            "definition": DEFINITIONS["bridge"]}


# ---- K4.1 timing

def _tf_context(run, base):
    zone, hour = run.get("day_tz") or "America/New_York", int(run.get("day_hour", 17))
    bars = aggregate(base, run["timeframe"], zone, hour)
    return bars, _with_last(bars, len(base["time"]))


def _pending_orders(run):
    """trade index -> the pending order record that filled it (matched by fill time, side and price)."""
    buckets = {}
    for o in run.get("orders") or []:
        if o.get("status") == "filled" and o.get("fill_price") is not None:
            buckets.setdefault((o.get("status_time"), o["side"]), []).append(o)
    found = {}
    for n, t in enumerate(run.get("trades") or []):
        for o in buckets.get((t["entry_time"], t["side"])) or ():
            if abs(o["fill_price"] - t["entry_price"]) < 1e-9:
                found[n] = o
                break
    return found


def _base_arrays(base):
    return (
        np.ascontiguousarray(base["time"], dtype=np.int64),
        np.ascontiguousarray(base["open"], dtype=np.float64),
        np.ascontiguousarray(base["high"], dtype=np.float64),
        np.ascontiguousarray(base["low"], dtype=np.float64),
        np.ascontiguousarray(base["close"], dtype=np.float64),
        np.ascontiguousarray(base["volume"], dtype=np.float64),
    )


def entry_timing(run, base) -> list:
    trades = run.get("trades") or []
    if not trades:
        return []
    native = rust_bridge.get_native("entry_exit")
    if native is not None:
        zone, hour = run.get("day_tz") or "America/New_York", int(run.get("day_hour", 17))
        bt, bo, bh, bl, bc, bv = _base_arrays(base)
        return native.entry_exit_timing(
            list(trades), list(run.get("orders") or []), bt, bo, bh, bl, bc, bv, run["timeframe"], zone, hour
        )
    times = np.asarray(base["time"])
    bars, last = _tf_context(run, base)
    pending, out = _pending_orders(run), []
    for n, t in enumerate(trades):
        order = pending.get(n)
        reference = order["placed_at"] if order else t["entry_time"]
        index = int(np.searchsorted(times, reference, side="left"))
        count = _closed(bars, last, reference, index)
        signal_close = float(bars["close"][count - 1]) if count else None
        risk = t.get("risk_price")
        out.append({"trade_id": t["id"], "source": "pending" if order else "market",
                    "kind": order["kind"] if order else None, "signal_time": int(reference), "signal_close": signal_close,
                    "entry_time": t["entry_time"], "entry_price": t["entry_price"],
                    "delay_minutes": int((t["entry_time"] - reference) // 60_000),
                    "entry_vs_signal_r": (t["entry_price"] - signal_close) * t["direction"] / risk if signal_close is not None and risk else None})
    return out


# ---- K4.1 variants

def _unsupported(trade, pending, first, ci):
    flags = trade.get("flags") or []
    if pending:
        return "pending_origin"
    if "partial_exit" in flags or "resized" in flags:
        return "resized"
    if trade["reason"] not in SUPPORTED_EXITS:
        return "exit_%s" % trade["reason"]
    if trade.get("initial_sl") is None:
        return "no_stop"
    if ci < 1:
        return "no_signal_candle"
    if int(first[ci]) != trade["entry_index"]:
        return "entry_inside_candle"
    return None


def _simulate(run, base, bars, trade, name, kind, delay, fraction, first, ci, xi, limit_candle, last_base):
    size = len(base["time"])
    lo = ci - 1 + delay
    top = min(xi + HORIZON, limit_candle)
    end_base = int(first[top + 1]) if top + 1 < len(first) else size
    b0, b1 = int(first[lo]), min(end_base, last_base)
    sub = {field: base[field][b0:b1] for field in ("time", "open", "high", "low", "close", "volume")}
    zone, hour = run.get("day_tz") or "America/New_York", int(run.get("day_hour", 17))
    sub_bars = aggregate(sub, run["timeframe"], zone, hour)
    side, sl, tp = trade["side"], trade["initial_sl"], trade.get("tp")
    time_exit = xi - 1 - lo if trade["reason"] in ("signal",) else None
    if time_exit is not None and time_exit < 1:
        return {"status": "not_filled", "reason": "entry_after_exit"}
    risk = trade["risk_price"]
    price = trade["entry_price"] - trade["direction"] * fraction * risk

    def on_bar(ctx):
        if ctx.index == 0:
            if kind == "limit":
                (ctx.buy_limit if side == "long" else ctx.sell_limit)(price, sl=sl, tp=tp, expires_bars=EXPIRY)
            else:
                (ctx.buy if side == "long" else ctx.sell)(sl=sl, tp=tp)
        if time_exit is not None and ctx.index == time_exit:
            ctx.cancel_orders()
            ctx.close()
    config = dict(run["config"], lots=trade["lots"], risk_percent=0.0)
    result = run_backtest(sub, sub_bars, on_bar, {}, config, run.get("symbol", ""), run["timeframe"], (zone, hour))
    if result["trades"]:
        done = result["trades"][0]
        same = (abs(done["entry_price"] - trade["entry_price"]) < 1e-9 and abs(done["exit_price"] - trade["exit_price"]) < 1e-9
                and done["exit_time"] == trade["exit_time"])
        return {"status": "filled", "entry_time": done["entry_time"], "entry_price": done["entry_price"],
                "exit_time": done["exit_time"], "exit_price": done["exit_price"], "exit_reason": done["reason"],
                "pnl": done["pnl"], "unresolved": done["reason"] == "end" and trade["reason"] in ("sl", "tp"),
                "matches_original": bool(same)}
    skipped = result["fills_report"]["skipped"]
    if skipped:
        return {"status": "skipped", "reason": sorted(skipped)[0]}
    order = result["orders"][0] if result["orders"] else {}
    return {"status": "not_filled", "reason": order.get("reason") or order.get("status") or "no_order"}


def entry_variants(run, base, max_trades=MAX_TRADES, ctl=NO_CONTROL) -> dict:
    trades = run.get("trades") or []
    if any("id" not in t for t in trades):
        raise MissingCapture("Run ini dibuat sebelum data capture ada: jalankan ulang backtest.")
    considered = trades[:max_trades]
    bars, _ = _tf_context(run, base)
    first = bars["first"]
    times = np.asarray(base["time"])
    last_base = int(np.searchsorted(times, int(run["last"]), side="right")) if run.get("last") is not None else len(times)
    limit_candle = int(np.searchsorted(first, last_base, side="left")) - 1
    pending = _pending_orders(run)
    variants = {name: {"name": name, "kind": kind, "cases": []} for name, kind, _, _ in VARIANTS}
    unsupported = []
    work = []
    for n, trade in enumerate(considered):
        ci = int(np.searchsorted(first, trade["entry_index"], side="right")) - 1
        reason = _unsupported(trade, n in pending, first, ci)
        if reason:
            unsupported.append({"trade_id": trade["id"], "reason": reason})
        else:
            work.append((trade, ci, int(np.searchsorted(first, trade["exit_index"], side="right")) - 1))
    total, done = len(work) * len(VARIANTS), 0
    ctl.progress(0, total, "Variasi entry")
    native = rust_bridge.get_native("entry_exit")
    if native is not None and work:
        zone, hour = run.get("day_tz") or "America/New_York", int(run.get("day_hour", 17))
        bt, bo, bh, bl, bc, bv = _base_arrays(base)
        first_arr = np.ascontiguousarray(first, dtype=np.int64)
        variant_names = [name for name, _, _, _ in VARIANTS]
        chunk_size = 32
        for pos in range(0, len(work), chunk_size):
            ctl.check()
            chunk = work[pos:pos + chunk_size]
            by_var = native.entry_exit_variants_chunk(
                bt, bo, bh, bl, bc, bv, first_arr, run.get("config") or {},
                run.get("symbol", ""), run["timeframe"], zone, hour,
                int(limit_candle), int(last_base), chunk,
            )
            for name, outcomes in zip(variant_names, by_var):
                variants[name]["cases"].extend(outcomes)
            done += len(chunk) * len(VARIANTS)
            ctl.progress(done, total, "Variasi entry")
        for variant in variants.values():
            variant["summary"] = native.entry_exit_variant_summary(variant["cases"])
    else:
        for trade, ci, xi in work:
            for name, kind, delay, fraction in VARIANTS:
                ctl.check()
                outcome = _simulate(run, base, bars, trade, name, kind, delay, fraction, first, ci, xi, limit_candle, last_base)
                variants[name]["cases"].append(dict({"trade_id": trade["id"], "original_pnl": trade["pnl"], "pnl": None,
                                                     "entry_price": None}, **outcome))
                done += 1
                ctl.progress(done, total, "Variasi entry")
        for variant in variants.values():
            variant["summary"] = _variant_summary(variant["cases"])
    return finite_safe({"version": VERSION, "run_id": run.get("id"), "trades_considered": len(considered),
                        "trades_total": len(trades), "limited": len(trades) > len(considered), "unsupported": unsupported,
                        "horizon_candles": HORIZON, "expiry_candles": EXPIRY, "definition": DEFINITIONS["variants"],
                        "variants": list(variants.values())})


def _variant_summary(cases) -> dict:
    filled = [c for c in cases if c["status"] == "filled"]
    missed = [c for c in cases if c["status"] == "not_filled"]
    original = math.fsum(c["original_pnl"] for c in cases)
    total = math.fsum(c["pnl"] for c in filled)
    return {"trades": len(cases), "filled": len(filled), "not_filled": len(missed),
            "skipped": sum(c["status"] == "skipped" for c in cases),
            "unresolved": sum(bool(c.get("unresolved")) for c in filled),
            "matches_original": sum(bool(c.get("matches_original")) for c in filled),
            "variant_total": total, "original_total": original, "delta_pnl": total - original,
            "filled_delta": total - math.fsum(c["original_pnl"] for c in filled),
            "missed_winners": sum(c["original_pnl"] > 0 for c in missed),
            "missed_winners_pnl": math.fsum(c["original_pnl"] for c in missed if c["original_pnl"] > 0),
            "avoided_losers": sum(c["original_pnl"] < 0 for c in missed),
            "avoided_losers_pnl": math.fsum(c["original_pnl"] for c in missed if c["original_pnl"] < 0),
            "small_sample": len(cases) < MIN_SAMPLE}


def stress_vs_bridge(bridge, stress) -> dict:
    """Compare the gross of the cost-sensitivity replays (engine, costs scaled to 0) with the bridge's gross."""
    zero = [s for s in stress["scenarios"] if s["multiplier"] == 0]
    chosen = next((s for s in zero if not s["swap"]), zero[0] if zero else None)
    engine_gross = chosen["metrics"]["net_profit"] if chosen else None
    return dict(stress, engine_gross=engine_gross, bridge_gross=bridge["gross"],
                difference=None if engine_gross is None else engine_gross - bridge["gross"],
                note="Selisih = efek jalur: biaya mengubah level SL/TP yang tersentuh, ukuran lot atau urutan trade, jadi run tanpa biaya "
                     "bukan sekadar run asli ditambah biaya. Stress adalah skenario alternatif dan tidak dijumlahkan ke jembatan.")
