"""User strategy and indicator files. Listing only parses them; running happens in a separate process.

This is crash isolation, not a security sandbox: a script can do anything your user account can.
"""
import ast
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .aggregate import TIMEFRAMES, BadRequest
from .control import Cancelled
from .storage import NotFound

SERVER_DIR = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^[A-Za-z0-9_]+$")


def _negative(node) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)) \
            and node.operand.value > 0
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
        and not isinstance(node.value, bool) and node.value < 0


def lookahead_warnings(tree) -> list:
    """Light static hints (not proof) for code that can peek at the future or at engine internals."""
    names = {"ctx"}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "on_bar" and node.args.args:
            names.add(node.args.args[0].arg)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__") \
                and isinstance(node.value, ast.Name) and node.value.id in names:
            found.append({"line": node.lineno, "code": "private_ctx",
                          "message": "Akses atribut privat %s.%s: bukan bagian API strategi dan bisa membocorkan "
                                     "keadaan engine." % (node.value.id, node.attr)})
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "shift":
            argument = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "periods"), None)
            if argument is not None and _negative(argument):
                found.append({"line": node.lineno, "code": "negative_shift",
                              "message": "shift(-k) membaca bar masa depan (look-ahead); gunakan shift positif."})
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            found.extend(htf_warnings(node, names))
    return sorted(found, key=lambda item: (item["line"], item["code"]))


READERS = {"read_parquet", "read_csv", "read_feather", "read_pickle", "read_hdf", "read_json", "read_excel"}


def htf_warnings(node, names) -> list:
    """Higher timeframe data must come from ctx.tf(...): it only returns candles that were already closed."""
    attribute = node.func.attr
    if attribute == "tf" and isinstance(node.func.value, ast.Name) and node.func.value.id in names:
        argument = node.args[0] if node.args else None
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str) and argument.value not in TIMEFRAMES:
            return [{"line": node.lineno, "code": "tf_unknown",
                     "message": "ctx.tf(%r): timeframe tidak dikenal. Pilihan: %s." % (argument.value, ", ".join(TIMEFRAMES))}]
    elif attribute == "resample":
        return [{"line": node.lineno, "code": "manual_htf",
                 "message": "resample() membuat candle timeframe tinggi sendiri, termasuk candle yang belum tutup "
                            "(look-ahead). Pakai ctx.tf(\"H4\" / \"D1\" / \"W1\")."}]
    elif attribute in READERS:
        return [{"line": node.lineno, "code": "external_data",
                 "message": "%s() membaca data di luar engine; data itu tidak ikut dipotong pada bar aktif "
                            "(look-ahead). Pakai ctx.tf untuk timeframe lebih tinggi." % attribute}]
    return []


def check_source(source: str) -> dict:
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        return {"ok": False, "error": "Baris %s: %s" % (error.lineno, error.msg), "warnings": []}
    return {"ok": True, "error": None, "warnings": lookahead_warnings(tree)}


def describe(path: Path) -> dict:
    info = {"name": path.stem, "params": {}, "pane": "main", "error": None, "warnings": []}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        info["warnings"] = lookahead_warnings(tree)
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id == "PARAMS":
                    info["params"] = ast.literal_eval(node.value)
                elif node.targets[0].id == "PANE":
                    info["pane"] = ast.literal_eval(node.value)
        json.dumps(info)
    except SyntaxError as error:
        info["error"] = "Baris %s: %s" % (error.lineno, error.msg)
    except (ValueError, TypeError, UnicodeDecodeError):
        info["params"] = {}
        info["error"] = "PARAMS dan PANE harus berupa nilai literal (angka, teks, dict)."
    return info


def listing(folder: Path) -> list:
    return [describe(path) for path in sorted(Path(folder).glob("*.py")) if NAME.match(path.stem)]


def find(folder: Path, name: str) -> Path:
    path = Path(folder) / ("%s.py" % name)
    if not NAME.match(name) or not path.is_file():
        raise NotFound("Script tidak ditemukan: %s" % name)
    return path


def execute(job: dict, timeout: float, cancel=None) -> dict:
    """Run one job in a child process. `cancel` (a threading.Event) kills the child and raises Cancelled."""
    with tempfile.TemporaryDirectory() as folder:
        job_file, out_file, err_file = Path(folder) / "job.json", Path(folder) / "out.json", Path(folder) / "err.txt"
        job_file.write_text(json.dumps(job))
        with open(err_file, "wb") as err:
            process = subprocess.Popen(
                [sys.executable, "-m", "app.worker", str(job_file), str(out_file)], cwd=str(SERVER_DIR),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        process.wait(timeout=0.05)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    if time.monotonic() > deadline:
                        raise BadRequest("Timeout: script dihentikan setelah %g detik." % timeout)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if not out_file.exists():
            tail = err_file.read_bytes().decode("utf-8", errors="replace")[-2000:]
            raise BadRequest("Script berhenti tanpa hasil (kode %s).\n%s" % (process.returncode, tail))
        output = json.loads(out_file.read_text())
    if "error" in output:
        raise BadRequest(output["error"])
    return output["result"]
