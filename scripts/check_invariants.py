#!/usr/bin/env python3
"""Fast static checks for mistakes this repository has made before (docs/quant-lab/kontrak-segel.md).

usage: check_invariants.py [repository root]   (exit 1 and one line per finding)

Rule 3 loads server/tests/test_seal_invariants.py, so run it with the project's Python (.venv/bin/python)."""
import ast
import importlib.util
import re
import sys
from pathlib import Path

# 1: a candle can be longer than its name says (DST), so a nominal length never bounds a seal. Each use left is named
NOMINAL_OK = {
    ("backtest.py", "_advance"): "only for bars without an `end`",
    ("backtest.py", "_deadline"): "expiry of a pending order, not a read",
    ("replay_sl.py", "replay"): "a window of N candles, cut at the run's own `last`",
    ("main.py", "create_study"): "window count; the last minute read is cut in do_selection_run",
}

# 2: functions that write a seal (or its partition) without taking the lock: every call of them must hold it
CALLER_HOLDS_THE_LOCK = {
    ("lab/service.py", "_frozen"): "self._frozen",
    ("lab/service.py", "_store_frozen"): "self._store_frozen",
    ("lab/service.py", "_migrated"): "self._migrated",
    ("lab/service.py", "_store_migrated"): "self._store_migrated",
    ("lab/ledger.py", "freeze"): "self.ledger.freeze",
    ("lab/ledger.py", "add_frozen"): "self.ledger.add_frozen",
    ("lab/ledger.py", "_seal"): "self._seal",
}
SEAL_INSERT = re.compile(r"INSERT\s+(OR\s+\w+\s+)?INTO\s+(lab_)?seals\b", re.I)

# 4: an entry here is the explicit preregistration that lets calibration be switched on (name the document)
PREREGISTERED = {}

ROUTE_FILES = ("server/app/paper/api.py", "server/app/lab/api.py")


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return "%s.%s" % (dotted(node.value), node.attr)
    return "?"


def walk(node, function=None, locked=False):
    """(node, name of the innermost function, inside `with ...seal_lock():`)"""
    for child in ast.iter_child_nodes(node):
        name, held = function, locked
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name, held = child.name, False  # a function defined under the lock may be called without it
        elif isinstance(child, ast.With):
            held = locked or any(isinstance(item.context_expr, ast.Call)
                                 and dotted(item.context_expr.func).split(".")[-1] in ("seal_lock", "lock")
                                 for item in child.items)
        yield child, name, held
        yield from walk(child, name, held)


def nominal_length(node):
    factors, todo = [], [node]
    while todo:
        part = todo.pop()
        if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Mult):
            todo += [part.left, part.right]
        else:
            factors.append(part)
    return any(isinstance(f, ast.Subscript) and dotted(f.value).split(".")[-1] == "TIMEFRAMES" for f in factors) \
        and any(isinstance(f, ast.Constant) and f.value == 1000 for f in factors)


def check_sources(root):
    app = root / "server" / "app"
    for path in sorted(app.rglob("*.py")):
        rel, text = path.relative_to(app).as_posix(), path.read_text(encoding="utf-8")
        where = lambda line: "server/app/%s:%d" % (rel, line)  # noqa: E731
        for number, line in enumerate(text.splitlines(), 1):
            if "prewhite-hac-v3" in line and rel not in PREREGISTERED:
                yield "%s: prewhite-hac-v3 tanpa praregistrasi (calibration)" % where(number)
        seen = set()
        for node, function, locked in walk(ast.parse(text)):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and rel not in PREREGISTERED:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(dotted(t).split(".")[-1] == "CALIBRATED" for t in targets) \
                        and not (isinstance(node.value, ast.Constant) and node.value.value is False):
                    yield "%s: CALIBRATED harus False tanpa praregistrasi (calibration)" % where(node.lineno)
            if isinstance(node, ast.BinOp) and node.lineno not in seen and nominal_length(node) \
                    and rel not in ("aggregate.py", "sealing.py") and (rel, function) not in NOMINAL_OK:
                seen.add(node.lineno)
                yield "%s: TIMEFRAMES[...] * 1000 di %s(); pakai bars['end'] atau sealing (duration)" % (where(node.lineno),
                                                                                                      function)
            holds = locked or (rel, function) in CALLER_HOLDS_THE_LOCK
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and SEAL_INSERT.search(node.value) \
                    and not holds:
                yield "%s: INSERT seal di luar seal_lock, di %s() (lock)" % (where(node.lineno), function)
            if not isinstance(node, ast.Call):
                continue
            called = dotted(node.func)
            if called.split(".")[-1] == "write_partition" and not holds:
                yield "%s: write_partition di luar seal_lock, di %s() (lock)" % (where(node.lineno), function)
            for (file, name), expression in CALLER_HOLDS_THE_LOCK.items():
                if rel == file and called == expression and not holds:
                    yield "%s: %s() dipanggil tanpa seal_lock, di %s() (lock)" % (where(node.lineno), name, function)
            if called.endswith(".with_suffix") and node.args and isinstance(node.args[0], ast.Constant) \
                    and node.args[0].value == ".tmp":
                yield "%s: .with_suffix('.tmp') dipakai dua penulis; pakai tempfile.mkstemp (tmp)" % where(node.lineno)


def declared_routes(path):
    for node, _, _ in walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and dotted(node.func) in ("app.get", "app.post", "app.put", "app.patch",
                                                                "app.delete") \
                and node.args and isinstance(node.args[0], ast.Constant):
            yield dotted(node.func)[4:].upper(), node.args[0].value, node.lineno


def check_routes(root):
    test = root / "server" / "tests" / "test_seal_invariants.py"
    if not test.exists():
        yield "server/tests/test_seal_invariants.py: tidak ada, route Lab/Paper tidak terdaftar di mana pun (route)"
        return
    sys.path[:0] = [str(root / "server"), str(root / "server" / "tests")]
    spec = importlib.util.spec_from_file_location("seal_manifest", test)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    listed = {(method, route) for method, route, *_ in module.PROBES} | set(module.EXEMPT)
    for rel in ROUTE_FILES:
        for method, route, line in declared_routes(root / rel):
            if (method, route) not in listed:
                yield "%s:%d: %s %s belum terdaftar di test_seal_invariants.py (route)" % (rel, line, method, route)


def main(argv):
    root = Path(argv[1] if len(argv) > 1 else Path(__file__).resolve().parents[1]).resolve()
    if not (root / "server" / "app").is_dir():
        print("bukan akar repositori: %s" % root)
        return 2
    sys.dont_write_bytecode = True
    found = list(check_sources(root)) + list(check_routes(root))
    for line in found:
        print(line)
    print("check_invariants: %d temuan" % len(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
