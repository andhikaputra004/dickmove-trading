"""K7 demo: the whole diagnosis flow on synthetic data with a bundled price action strategy (smc_sweep_bos).

Old (legacy) run and new run -> Diagnosis -> findings -> experiment -> selection study -> lock -> one final evaluation -> export.
Synthetic data only; nothing outside a temporary folder is touched. Usage: python demo_k7.py [seed] > demo-k7.md
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent / "tests"))
from diag_scenarios import walk  # noqa: E402
from app.main import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CONFIG = {"spread": 0.3, "slippage": 0.05, "commission": 2.0, "contract_size": 100.0, "risk_percent": 0.5, "leverage": 100}
STEPS = []


def step(title, ok, detail=""):
    STEPS.append(ok)
    print("- **%s** %s%s" % ("OK" if ok else "GAGAL", title, (" — " + detail) if detail else ""))


def csv_text(seed, days):
    base = walk(seed, 24 * 60 * days, start=2000.0, step=0.5)
    start = datetime(2024, 1, 2, tzinfo=timezone.utc)
    rows = ["time,open,high,low,close,volume"]
    for i in range(len(base["close"])):
        rows.append("%s,%.4f,%.4f,%.4f,%.4f,1" % ((start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M"), base["open"][i],
                                                  base["high"][i], base["low"][i], base["close"][i]))
    return "\n".join(rows) + "\n"


def main(seed=7, days=40):
    print("# Demo K7 (data sintetis, strategi bawaan smc_sweep_bos)\n")
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("data",):
            (Path(tmp) / name).mkdir()
        app = create_app(Path(tmp) / "data", ROOT / "strategies", ROOT / "indicators", script_timeout=120)
        with TestClient(app) as client:
            upload = client.post("/api/datasets", data={"symbol": "XAUUSD"}, files={"file": ("d.csv", csv_text(seed, days), "text/csv")})
            ds = upload.json()["id"]
            step("dataset sintetis XAUUSD %d hari diimpor" % days, upload.status_code == 200)
            body = {"dataset_id": ds, "strategy": "smc_sweep_bos", "timeframe": "M5", "config": CONFIG}
            # an old run: made while capture was off, so it has no ids/initial risk/MFE-MAE
            os.environ["DICKMOVE_DIAG_CAPTURE"] = "0"
            old = client.post("/api/backtests", json=body).json()
            del os.environ["DICKMOVE_DIAG_CAPTURE"]
            step("run lama (legacy) tersimpan: %d trade, capture.legacy=%s" % (old["metrics"]["trades"], old["capture"]["legacy"]),
                 old["capture"]["legacy"] is True)
            diagnosis_old = client.get("/api/runs/%s/diagnosis" % old["id"])
            export_old = client.get("/api/runs/%s/trades.csv" % old["id"])
            step("run lama: Diagnosis ditolak jelas (409), ekspor tetap jalan", diagnosis_old.status_code == 409 and export_old.status_code == 200,
                 diagnosis_old.json()["detail"][:70])
            new = client.post("/api/backtests", json=body).json()
            same = {k: old["metrics"][k] for k in ("trades", "net_profit")} == {k: new["metrics"][k] for k in ("trades", "net_profit")}
            step("run baru: hasil trade identik dengan run lama (U-1): %s trade, net %.2f" % (new["metrics"]["trades"], new["metrics"]["net_profit"]), same)
            diag = client.get("/api/runs/%s/diagnosis" % new["id"])
            groups = diag.json()["dimensions"] if diag.status_code == 200 and "dimensions" in diag.json() else diag.json()
            step("Diagnosis run baru (sesi/hari/jam/arah/regime/volatilitas/HTF)", diag.status_code == 200)
            replay = client.get("/api/runs/%s/replay-sl" % new["id"])
            step("replay setelah SL", replay.status_code == 200)
            ee = client.get("/api/runs/%s/entry-exit" % new["id"])
            step("analisis entry/exit + jembatan biaya", ee.status_code == 200)
            found = client.get("/api/runs/%s/findings" % new["id"])
            items = found.json()["findings"]
            step("temuan: %d (rekomendasi hanya untuk bukti kuat: %d)" % (len(items), sum(1 for f in items if f["recommendation"])), found.status_code == 200)
            change = next((f["hypothesis"]["experiment"] for f in items if f["hypothesis"]["experiment"]), None) \
                or {"type": "param", "name": "lookback", "value": 30}
            experiment = client.post("/api/experiments", json={"run_id": new["id"], "change": change})
            record = experiment.json()
            verdict = (record.get("comparison") or {}).get("verdict")
            step("eksperimen satu perubahan %s → status %s, verdict %s" % (change, record.get("status"), verdict), experiment.status_code == 200)
            export_new = [client.get("/api/runs/%s/%s" % (new["id"], f)).status_code for f in ("trades.csv", "equity.csv", "export.json", "report.html")]
            step("ekspor run baru (trades/equity/json/html)", export_new == [200] * 4)
            study = client.post("/api/selection", json={
                "dataset_id": ds, "strategy": "smc_sweep_bos", "timeframe": "M5", "config": CONFIG,
                "axes": [{"param": "lookback", "values": [10, 20, 30]}], "n_folds": 2, "train_ratio": 0.7, "embargo_bars": 12,
                "criteria": {"min_test_trades": 3}})
            study = study.json()
            step("study dibuat, kriteria terkunci, periode final disegel; contamination=%s" % study["contamination"], study["status"] == "created")
            blocked = client.post("/api/backtests", json=body).status_code
            step("backtest yang menyentuh periode final ditolak (403)", blocked == 403)
            ranked = client.post("/api/selection/%s/run" % study["id"]).json()
            o = ranked["overfitting"]
            step("ranking: %s; penurunan rata-rata %s%%; WFE %s" % ([r["params"]["lookback"] for r in ranked["ranking"]],
                 None if o["mean_degradation_percent"] is None else round(o["mean_degradation_percent"], 1), o["walk_forward_efficiency"]),
                 ranked["status"] == "ranked" and "final" not in ranked)
            pick = next((r["index"] for r in ranked["ranking"] if r["eligible"]), None)
            if pick is None:
                step("tidak ada kandidat layak; data demo terlalu sedikit trade", False)
            else:
                locked = client.post("/api/selection/%s/lock" % study["id"], json={"candidate": pick}).json()
                step("kandidat dikunci: %s" % locked["locked"]["params"].get("lookback"), locked["status"] == "locked")
                final = client.post("/api/selection/%s/evaluate-final" % study["id"])
                again = client.post("/api/selection/%s/evaluate-final" % study["id"]).status_code
                fin = final.json().get("final") or {}
                step("evaluasi final satu kali: %s, expectancy final %s vs pengembangan %s; evaluasi kedua → %d" % (
                    fin.get("status"), fin.get("expectancy"), fin.get("development_expectancy"), again), final.status_code == 200 and again == 409)
                exported = client.get("/api/runs/%s/trades.csv" % fin["run_id"]).status_code if fin.get("run_id") else None
                step("run final bisa diekspor setelah segel dibuka", exported == 200)
            audit = [row["action"] for row in client.get("/api/selection/%s/audit" % study["id"]).json()]
            step("jejak audit: %s" % ", ".join(dict.fromkeys(audit)), {"created", "criteria_saved", "ranked", "final_evaluated"} <= set(audit))
    print("\n**Hasil: %d/%d langkah lulus.**" % (sum(STEPS), len(STEPS)))
    return 0 if all(STEPS) else 1


if __name__ == "__main__":
    sys.exit(main(*(int(a) for a in sys.argv[1:])))
