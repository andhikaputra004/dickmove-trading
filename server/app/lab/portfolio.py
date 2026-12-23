"""Q10: does B still beat C when both markets share one USD account?

Every fold starts a B and a C account with the same capital. Entries come from the same detector and schedule as the
single market attempt; `account.simulate` runs them against one balance. Allocation weights only act through risk
sizing: "equal" is 1/N, "min_variance" is fitted on the daily returns of each sleeve alone in the train window."""
import itertools

import numpy as np
import pandas as pd

from ..aggregate import FIELDS
from ..backtest import rollover_nights
from . import account, runner, stats
from .account import simulate  # noqa: F401  (the study's simulator)
from .data import DAY_HOUR, DAY_TZ
from .robustness import left_out

MIN_PANEL_DAYS = 20
GRID = 100  # weights in steps of 1/GRID
MAX_ROWS = 2000


def session_day(times) -> np.ndarray:
    """Days since 1970 of the NY 17:00 trading day of each minute, named by the date on which the day ends."""
    local = pd.DatetimeIndex(np.asarray(times).astype("datetime64[ms]")).tz_localize("UTC").tz_convert(DAY_TZ)
    shifted = local.tz_localize(None) + pd.Timedelta(hours=24 - DAY_HOUR)
    return shifted.values.astype("datetime64[D]").astype(np.int64)


def sleeve(market, symbol, config, rule, entries, exits, low: int, high: int, weight=1.0, rate=1.0,
           inverse=False, nights=None) -> dict:
    """One market over the M15 bars [low, high): its minutes and, per minute index, what was decided before it."""
    m15, base = market.m15, market.base
    start = int(m15["first"][low])
    stop = int(m15["first"][high]) if high < len(market) else len(base["time"])
    if nights is None:
        swaps = config["swap_long"] or config["swap_short"]
        nights = (rollover_nights(base["time"][:stop], DAY_TZ, DAY_HOUR, int(config["swap_triple_day"]))
                  if swaps else np.zeros(stop, dtype=np.int64))
    intents = []
    # an exit and an entry decided on the same bar: the entry replaces the exit, as in the engine
    for bar, _ in exits.items():
        if low <= bar < high - 1 and bar not in entries:
            intents.append({"at": int(m15["first"][bar + 1]) - start, "kind": "exit"})
    for bar, (side, stop_price, opp) in entries.items():
        if low <= bar < high - 1:
            intents.append({"at": int(m15["first"][bar + 1]) - start, "kind": "entry",
                            "direction": 1 if side == "long" else -1, "stop": float(stop_price),
                            "target_r": float(rule["target_r"]), "tag": int(opp["i0"])})
    out = {key: base[key][start:stop] for key in ("time", "open", "high", "low", "close")}
    out.update(symbol=symbol, nights=np.asarray(nights)[start:stop], intents=intents, weight=weight, rate=rate,
               inverse=inverse)
    for key in ("spread", "slippage", "commission", "swap_long", "swap_short", "contract_size", "leverage", "lots"):
        out[key] = float(config[key])
    return out


def ledoit_wolf(returns) -> tuple:
    """(covariance, shrinkage) towards the scalar target mu*I, with the Ledoit-Wolf intensity."""
    x = np.asarray(returns, dtype=float)
    x = x - x.mean(axis=0)
    days, n = x.shape
    sample = x.T @ x / days
    mu = float(np.trace(sample)) / n
    target = mu * np.eye(n)
    distance = float(((sample - target) ** 2).sum()) / n
    noise = sum(float(((np.outer(row, row) - sample) ** 2).sum()) for row in x) / days ** 2 / n
    shrink = 1.0 if distance == 0 else min(noise, distance) / distance
    return (1 - shrink) * sample + shrink * target, float(shrink)


def min_variance(cov, drift, kappa: float, cap: float) -> np.ndarray:
    """Long only weights summing to 1 that minimize w'Σw + kappa·Σ|w − drift|, searched on a fixed grid."""
    n = len(drift)
    top = int(round(cap * GRID))
    candidates = [np.array(parts + (GRID - sum(parts),)) / GRID
                  for parts in itertools.product(range(top + 1), repeat=n - 1)
                  if 0 <= GRID - sum(parts) <= top]
    if np.all(drift <= cap + 1e-12):
        candidates.insert(0, np.asarray(drift, dtype=float))
    if not candidates:
        raise ValueError("Cap bobot terlalu kecil untuk jumlah aset.")
    grid = np.array(candidates)
    cost = np.einsum("ij,jk,ik->i", grid, cov, grid) + kappa * np.abs(grid - drift).sum(axis=1)
    return grid[int(np.argmin(cost))]


def allocate(returns, drift, kappa: float, cap: float) -> dict:
    """Weights from a train panel; falls back to 1/N, and says so, when the panel cannot carry an estimate."""
    n = len(drift)
    equal = np.full(n, 1.0 / n)
    panel = np.asarray(returns, dtype=float)
    reason = None
    if panel.ndim != 2 or len(panel) < MIN_PANEL_DAYS:
        reason = "panel train hanya %d hari (minimal %d)" % (len(panel), MIN_PANEL_DAYS)
    elif np.any(panel.std(axis=0) == 0):
        reason = "salah satu sleeve tidak pernah bergerak di train"
    if reason:
        return {"weights": equal, "fallback": reason, "covariance": None, "shrinkage": None}
    cov, shrink = ledoit_wolf(panel)
    eigen = np.linalg.eigvalsh(cov)
    weights = min_variance(cov, drift, kappa, cap)
    return {"weights": weights, "fallback": None, "covariance": cov.tolist(), "shrinkage": shrink,
            "condition": float(eigen[-1] / eigen[0]) if eigen[0] > 0 else None, "days": len(panel)}


def correlation_shock(cov, weights, rho: float = 0.9) -> dict:
    cov, weights = np.asarray(cov), np.asarray(weights)
    sd = np.sqrt(np.diag(cov))
    shocked = np.outer(sd, sd) * np.where(np.eye(len(sd), dtype=bool), 1.0, rho)
    return {"rho": rho, "sd": float(np.sqrt(weights @ cov @ weights)),
            "sd_shocked": float(np.sqrt(weights @ shocked @ weights))}


def clip(bases: list) -> list:
    """Every market cut to the period they all cover."""
    start = max(int(b["time"][0]) for b in bases)
    end = min(int(b["time"][-1]) for b in bases)
    if start >= end:
        raise ValueError("Partisi pengembangan tidak punya periode bersama.")
    out = []
    for base in bases:
        low, high = np.searchsorted(base["time"], [start, end + 1])
        out.append({field: base[field][low:high] for field in FIELDS})
    return out


class Book:
    """The sleeves of one study: what each market would do in every window."""

    def __init__(self, markets, items):
        self.markets = markets
        self.items = items
        self.symbols = [item["symbol"] for item in items]
        folds = markets[0].folds(items[0]["spec"]["folds"])
        m15 = markets[0].m15
        self.folds = [{"fold": f["fold"],
                       "train": (int(m15["time"][f["train_start"]]), int(m15["end"][f["train_end"] - 1])),
                       "test": (int(m15["time"][f["test_start"]]), int(m15["end"][f["test_end"] - 1]))}
                      for f in folds]
        self.nights = []
        for market, item in zip(markets, items):
            costs = item["spec"]["costs"]
            self.nights.append(rollover_nights(market.base["time"], DAY_TZ, DAY_HOUR, int(costs["swap_triple_day"]))
                               if costs["swap_long"] or costs["swap_short"]
                               else np.zeros(len(market.base["time"]), dtype=np.int64))
        self.gap_days = set()
        for market in markets:
            jumps = np.flatnonzero(np.diff(market.segment)) + 1
            self.gap_days |= {market.day_names[int(market.day[i])] for i in jumps.tolist()}
        self._plans = {}

    def plan(self, j: int, window: tuple, arm: str) -> tuple:
        key = (j, window, arm)
        if key not in self._plans:
            market, item = self.markets[j], self.items[j]
            low = int(np.searchsorted(market.m15["time"], window[0]))
            high = int(np.searchsorted(market.m15["time"], window[1]))
            rule = item["spec"]["rule"]
            found = market.detect(rule, low, high)
            entries, exits, _ = runner.schedule(market, found, arm, rule, item["tick"], high)
            self._plans[key] = (low, high, entries, exits)
        return self._plans[key]

    def sleeve(self, j: int, window: tuple, arm: str, factor: float, weight: float, rate: dict) -> dict:
        market, item = self.markets[j], self.items[j]
        low, high, entries, exits = self.plan(j, window, arm)
        spec = item["spec"]
        config = dict(spec["costs"], **spec["account"])
        for key in ("spread", "slippage", "commission"):
            config[key] *= factor
        return sleeve(market, item["symbol"], config, spec["rule"], entries, exits, low, high, weight,
                      rate["rate"], rate["inverse"], self.nights[j])

    def run(self, window, arm, factor, weights, rates, acc, without=None) -> dict:
        sleeves = [self.sleeve(j, window, arm, factor, float(weights[j]), rates[j]) for j in range(len(self.items))]
        if without is not None:
            sleeves[without]["intents"] = []
        return account.simulate(sleeves, acc)

    def alone(self, j, window, arm, rates, acc, weight=1.0) -> dict:
        return account.simulate([self.sleeve(j, window, arm, 1.0, weight, rates[j])], acc)


def daily_returns(rows, capital) -> dict:
    before, out = capital, {}
    for row in rows:
        out[row["session_date"]] = (row["equity_close"] - before) / capital
        before = row["equity_close"]
    return out


def underwater(equity, capital) -> tuple:
    values = np.asarray(equity, dtype=float)
    peak = np.maximum.accumulate(np.maximum(values, capital))
    run, longest = 0, 0
    for below in (values < peak).tolist():
        run = run + 1 if below else 0
        longest = max(longest, run)
    return float(100 * (1 - values / peak).max()), longest


def report(symbols, runs, capital) -> dict:
    """One arm over all folds: daily ledger, costs, drawdown, turnover, concentration, contribution per market."""
    days, trades, events, drawdowns, recovery = [], [], [], [], []
    concentration, levels, equities = 0.0, [], []
    for fold, result in runs:
        days += [dict(row, fold=fold) for row in result["days"]]
        trades += [dict(t, fold=fold) for t in result["trades"]]
        events += [dict(e, fold=fold) for e in result["events"]]
        worst, longest = underwater([row["equity_close"] for row in result["days"]], capital)
        drawdowns.append(worst)
        recovery.append(longest)
        for row in result["days"]:
            equities.append(row["equity_close"])
            total = sum(row["notional"].values())
            if total > 0:
                concentration = max(concentration, max(row["notional"].values()) / total)
            if row["min_level"] is not None:
                levels.append(row["min_level"])
    contribution = {s: {"pnl": float(sum(t["pnl"] for t in trades if t["symbol"] == s)),
                        "fills": sum(t["symbol"] == s for t in trades)} for s in symbols}
    traded = sum(t["entry_notional"] + t["exit_notional"] for t in trades)
    rejected = {}
    for event in events:
        rejected[event["reason"]] = rejected.get(event["reason"], 0) + 1
    totals = {"pnl": float(sum(t["pnl"] for t in trades)), "fills": len(trades),
              "commission": float(sum(t["commission"] for t in trades)), "swap": float(sum(t["swap"] for t in trades)),
              "costs": float(sum(t["commission"] - t["swap"] for t in trades)),
              "max_drawdown_percent": max(drawdowns, default=0.0), "recovery_days": max(recovery, default=0),
              "turnover": float(traded / np.mean(equities)) if equities else 0.0,
              "max_concentration": float(concentration), "min_margin_level": min(levels, default=None),
              "stop_outs": sum(t["reason"] == "stop_out" for t in trades), "rejected": rejected}
    return {"days": days, "totals": totals, "contribution": contribution, "trades": trades[:MAX_ROWS],
            "events": events[:MAX_ROWS], "truncated": len(trades) > MAX_ROWS or len(events) > MAX_ROWS}


def paired(book, control, treatment, capital, criteria, params) -> dict:
    def rows(report_):
        return [{"fold": d["fold"], "session_date": d["session_date"], "equity_close": d["equity_close"],
                 "quality": "gap" if d["session_date"] in book.gap_days else "ok"} for d in report_["days"]]

    pairs = stats.daily_pairs(rows(control), rows(treatment), capital)
    out = stats.estimate(pairs["values"], pairs["domains"], criteria["delta_bp"], criteria["block_days"],
                         params["replicates"], params["seed"], folds=pairs["folds"])
    out["daily_diff"] = [dict(d, bp=v) for d, v in zip(pairs["dates"], pairs["values"])]
    read = stats.read_days(pairs["domains"], pairs["folds"])  # stress and the estimate speak of the same days
    out["mean_read_bp"] = float(np.mean(np.asarray(pairs["values"])[read]))
    return out


def study(markets, job, progress) -> dict:
    items, params, extra = job["protocols"], job["params"], job["extra"]
    order = sorted(range(len(items)), key=lambda j: items[j]["symbol"])
    items = [items[j] for j in order]
    rates = [extra["rates"][item["symbol"]] for item in items]
    bases = clip([markets[j].base for j in order])
    book = Book([runner.Market(base) for base in bases], items)
    symbols, n = book.symbols, len(items)
    capital = params["capital"]
    acc = {k: params[k] for k in ("capital", "stop_out_level", "sizing", "risk_percent")}
    equal = np.full(n, 1.0 / n)
    cases = [(case, factor) for case, factor in runner.COST_CASES]
    total, done = len(book.folds) * len(runner.ARMS), 0
    runs = {(arm, name): [] for arm in runner.ARMS
            for name in [c for c, _ in cases] + ["without_%s" % s for s in symbols]}
    folds, drift = [], {arm: equal for arm in runner.ARMS}
    alone = {arm: 0.0 for arm in runner.ARMS}
    turnover_target = {arm: 0.0 for arm in runner.ARMS}
    for fold in book.folds:
        summary = {"fold": fold["fold"], "test_start": fold["test"][0], "test_end": fold["test"][1], "weights": {}}
        for arm in runner.ARMS:
            progress(done, total)
            weights, note = equal, {"fallback": None}
            if params["allocation"] == "min_variance":
                panel = [daily_returns(book.alone(j, fold["train"], arm, rates, acc)["days"], capital)
                         for j in range(n)]
                common = sorted(set.intersection(*[set(p) for p in panel]))
                found = allocate([[p[d] for p in panel] for d in common], drift[arm], params["kappa"], params["cap"])
                weights = found["weights"]
                note = {k: v for k, v in found.items() if k != "weights"}
                if found["covariance"] is not None:
                    note["correlation_shock"] = correlation_shock(found["covariance"], weights)
            turnover_target[arm] += float(0.5 * np.abs(weights - drift[arm]).sum())
            drift[arm] = weights
            summary["weights"][arm] = dict(note, weights={s: float(w) for s, w in zip(symbols, weights)})
            for case, factor in cases:
                runs[(arm, case)].append((fold["fold"], book.run(fold["test"], arm, factor, weights, rates, acc)))
            for j, symbol in enumerate(symbols):
                runs[(arm, "without_%s" % symbol)].append(
                    (fold["fold"], book.run(fold["test"], arm, 1.0, weights, rates, acc, without=j)))
                alone[arm] += sum(t["pnl"] for t in
                                  book.alone(j, fold["test"], arm, rates, acc, float(weights[j]))["trades"])
            done += 1
        folds.append(summary)
    progress(total, total)
    reports = {key: report(symbols, value, capital) for key, value in runs.items()}
    criteria = items[0]["spec"]["criteria"]
    compare = lambda name: paired(book, reports[("control", name)], reports[("bos", name)], capital, criteria, params)
    primary = compare("base")
    stress = {name: compare(name)["mean_read_bp"]
              for name in ["x1.5", "x2"] + ["without_%s" % s for s in symbols]}
    arms = {}
    for arm in runner.ARMS:
        arms[arm] = reports[(arm, "base")]
        arms[arm]["totals"]["turnover_target"] = turnover_target[arm]
        arms[arm]["independent_sleeves_pnl"] = float(alone[arm])
    people = primary["population"]
    used = people["days_used"] or people["days_total"]
    evidence = [{"name": "portfolio.delta_bp", "kind": "delta_bp", "arm": "bos-control", "slice": "test",
                 "n": used, "population": people, "value": primary["estimate"], "unit": "bp_per_day",
                 "ci": [primary["ci_low"], primary["ci_high"]], "p_raw": primary["p"],
                 "inference": "descriptive",
                 "quality": "ok" if used >= stats.BLOCK_DAYS_PER_FOLD * criteria["block_days"]
                 and not primary["degenerate"] else "insufficient"}]
    warnings = ["Perbandingan portofolio bersifat sekunder dan tidak masuk keluarga Holm.",
                "Tanpa netting margin antar aset; ukuran yang tidak muat diperkecil pro rata."]
    if people["days_excluded"]:
        warnings.append(left_out(people))
    if params["sizing"] == "fixed":
        warnings.append("Sizing lot tetap: bobot alokasi tidak mengubah ukuran.")
    return {"symbols": symbols, "allocation": params["allocation"], "sizing": params["sizing"], "folds": folds,
            "arms": arms, "paired": primary, "stress": stress, "warnings": warnings, "evidence": evidence}
