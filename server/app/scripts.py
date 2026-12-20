"""User strategy and indicator files. Listing only parses them; running happens in a separate process.

This is crash isolation, not a security sandbox: a script can do anything your user account can.
"""
import ast
import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import rust_bridge
from .aggregate import TIMEFRAMES, BadRequest
from .control import Cancelled
from .storage import NotFound

SERVER_DIR = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^[A-Za-z0-9_]+$")
_BATCH_LOCAL = threading.local()


def _negative(node) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)) \
            and node.operand.value > 0
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
        and not isinstance(node.value, bool) and node.value < 0


def _ctx_names(tree) -> set:
    names = {"ctx"}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "on_bar" and node.args.args:
            names.add(node.args.args[0].arg)
    return names


def _unwrap_str(node):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str" and node.args:
        return node.args[0]
    return node


def _param_key(node, param_aliases: set):
    """Extract parameter key + optional fallback literal from `ctx.params["k"]`, `p["k"]`, or `p.get("k", "H4")`."""
    node = _unwrap_str(node)
    if isinstance(node, ast.Subscript):
        is_params = (isinstance(node.value, ast.Attribute) and node.value.attr == "params") \
            or (isinstance(node.value, ast.Name) and node.value.id in param_aliases)
        if is_params and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            return node.slice.value, None
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        target = node.func.value
        is_params = (isinstance(target, ast.Attribute) and target.attr == "params") \
            or (isinstance(target, ast.Name) and target.id in param_aliases)
        if is_params and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            fallback = None
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                fallback = node.args[1].value
            return node.args[0].value, fallback
    return None, None


def detect_mtf(tree, params: dict = None) -> dict:
    """Static detection of ctx.tf(...) usage (literal timeframes, PARAMS lookups, or dynamic variables)."""
    names = _ctx_names(tree)
    param_aliases = {"params"}
    var_literals = {}
    var_params = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target = node.targets[0].id
            value = node.value
            if isinstance(value, ast.Attribute) and value.attr == "params" \
                    and isinstance(value.value, ast.Name) and value.value.id in names:
                param_aliases.add(target)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target = node.targets[0].id
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                var_literals[target] = value.value
            else:
                key, fallback = _param_key(value, param_aliases)
                if key is not None:
                    var_params[target] = (key, fallback)
    uses_mtf = False
    found_tfs = set()
    found_params = set()
    declared = params if isinstance(params, dict) else {}

    def record_param(key, fallback):
        found_params.add(key)
        default = declared.get(key, fallback)
        if isinstance(default, str) and default in TIMEFRAMES:
            found_tfs.add(default)

    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "tf" and isinstance(node.func.value, ast.Name)
                and node.func.value.id in names):
            continue
        uses_mtf = True
        arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), None)
        if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "str" and arg.args:
            arg = arg.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            if arg.value in TIMEFRAMES:
                found_tfs.add(arg.value)
        elif isinstance(arg, ast.Name):
            if arg.id in var_literals and var_literals[arg.id] in TIMEFRAMES:
                found_tfs.add(var_literals[arg.id])
            elif arg.id in var_params:
                record_param(*var_params[arg.id])
        elif arg is not None:
            key, fallback = _param_key(arg, param_aliases)
            if key is not None:
                record_param(key, fallback)

    return {
        "uses_mtf": uses_mtf,
        "higher_timeframes": sorted(found_tfs, key=TIMEFRAMES.__getitem__),
        "mtf_params": sorted(found_params),
    }


def _extract_params(tree) -> dict:
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id == "PARAMS":
            try:
                value = ast.literal_eval(node.value)
                return value if isinstance(value, dict) else {}
            except (ValueError, TypeError):
                return {}
    return {}


def lookahead_warnings(tree) -> list:
    """Light static hints (not proof) for code that can peek at the future or at engine internals."""
    names = _ctx_names(tree)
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
        return {"ok": False, "error": "Baris %s: %s" % (error.lineno, error.msg), "warnings": [],
                "uses_mtf": False, "higher_timeframes": [], "mtf_params": []}
    mtf = detect_mtf(tree, _extract_params(tree))
    return {"ok": True, "error": None, "warnings": lookahead_warnings(tree), **mtf}


def describe(path: Path) -> dict:
    info = {"name": path.stem, "params": {}, "pane": "main", "error": None, "warnings": [],
            "uses_mtf": False, "higher_timeframes": [], "mtf_params": []}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        info["warnings"] = lookahead_warnings(tree)
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id == "PARAMS":
                    info["params"] = ast.literal_eval(node.value)
                elif node.targets[0].id == "PANE":
                    info["pane"] = ast.literal_eval(node.value)
        info.update(detect_mtf(tree, info["params"] if isinstance(info["params"], dict) else {}))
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
    worker = getattr(_BATCH_LOCAL, "worker", None)
    if worker is not None:
        return worker.execute(job, timeout, cancel)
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


class BatchWorker:
    """One persistent isolated child process (`python -m app.worker --batch`) shared across a batch of jobs.

    Caches Parquet loading and aggregation inside the child while preserving crash isolation, timeouts,
    and cooperative cancel (killing the child immediately). Thread-safe for concurrent callers.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._tmp = None
        self._err_path = None
        self._err_handle = None

    def _start(self):
        self._close_proc()
        self._tmp = tempfile.TemporaryDirectory()
        self._err_path = Path(self._tmp.name) / "err.txt"
        self._err_handle = open(self._err_path, "wb")
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "app.worker", "--batch"],
            cwd=str(SERVER_DIR),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._err_handle,
        )

    def _close_proc(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            try:
                if proc.stdout and not proc.stdout.closed:
                    proc.stdout.close()
            except OSError:
                pass
        if self._err_handle is not None:
            try:
                self._err_handle.close()
            except OSError:
                pass
            self._err_handle = None
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None
            self._err_path = None

    def _err_tail(self) -> str:
        if self._err_path and self._err_path.is_file():
            return self._err_path.read_bytes().decode("utf-8", errors="replace")[-2000:]
        return ""

    def execute(self, job: dict, timeout: float, cancel=None) -> dict:
        with self._lock:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            proc = self._proc
            try:
                payload = (json.dumps(job, allow_nan=False) + "\n").encode("utf-8")
                proc.stdin.write(payload)
                proc.stdin.flush()
            except OSError:
                tail = self._err_tail()
                rc = proc.poll()
                self._close_proc()
                raise BadRequest("Script berhenti tanpa hasil (kode %s).\n%s" % (rc, tail))

            deadline = time.monotonic() + timeout
            sel = selectors.DefaultSelector()
            fd = proc.stdout.fileno()
            sel.register(fd, selectors.EVENT_READ)
            buf = bytearray()
            try:
                while True:
                    if cancel is not None and cancel.is_set():
                        self._close_proc()
                        raise Cancelled()
                    if time.monotonic() > deadline:
                        self._close_proc()
                        raise BadRequest("Timeout: script dihentikan setelah %g detik." % timeout)
                    events = sel.select(timeout=0.05)
                    if not events:
                        if proc.poll() is not None:
                            tail = self._err_tail()
                            rc = proc.returncode
                            self._close_proc()
                            raise BadRequest("Script berhenti tanpa hasil (kode %s).\n%s" % (rc, tail))
                        continue
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        proc.wait()
                        tail = self._err_tail()
                        rc = proc.returncode
                        self._close_proc()
                        raise BadRequest("Script berhenti tanpa hasil (kode %s).\n%s" % (rc, tail))
                    buf.extend(chunk)
                    nl = buf.find(b"\n")
                    if nl != -1:
                        line = bytes(buf[:nl]).decode("utf-8")
                        break
            finally:
                sel.close()

            output = json.loads(line)
            if "error" in output:
                raise BadRequest(output["error"])
            return output["result"]

    def close(self):
        with self._lock:
            self._close_proc()


@contextmanager
def batch_session():
    """Bind a persistent isolated `BatchWorker` for `execute()` calls on this thread when `DICKMOVE_RUST_WORKER` is active."""
    if rust_bridge.get_native("worker") is None or getattr(_BATCH_LOCAL, "worker", None) is not None:
        yield execute
        return
    worker = BatchWorker()
    _BATCH_LOCAL.worker = worker
    try:
        yield execute
    finally:
        _BATCH_LOCAL.worker = None
        worker.close()
