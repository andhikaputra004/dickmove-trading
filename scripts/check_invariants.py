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
NOMINAL_OK = {  # (file, function): (how many uses, why); one more use there is a finding again
    ("backtest.py", "_advance"): (1, "only for bars without an `end`"),
    ("backtest.py", "_deadline"): (1, "expiry of a pending order, not a read"),
    ("replay_sl.py", "replay"): (1, "a window of N candles, cut at the run's own `last`"),
    ("main.py", "create_study"): (1, "window count; the last minute read is cut in do_selection_run"),
}

# 2: functions that write a seal (or its partition) without taking the lock: every call of them must hold it.
# name of the function -> the file it is defined in
CALLER_HOLDS_THE_LOCK = {
    "_frozen": "lab/service.py",
    "_store_frozen": "lab/service.py",
    "_migrated": "lab/service.py",
    "_store_migrated": "lab/service.py",
    "add_frozen": "lab/ledger.py",
    "_seal": "lab/ledger.py",
    "freeze": "lab/ledger.py",  # only as `ledger.freeze`: Lab.freeze and Paper.freeze take care of themselves
}
SEAL_INSERT = re.compile(r"(INSERT(\s+OR\s+\w+)?|REPLACE)\s+INTO\s+(lab_)?seals\b", re.I)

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
                                 and (dotted(item.context_expr.func).split(".")[-1] == "seal_lock"
                                      or dotted(item.context_expr.func) == "self.lock")  # Paper is given it
                                 for item in child.items)
        yield child, name, held
        yield from walk(child, name, held)


def timeframe_lookup(node, aliases=()):
    """TIMEFRAMES[...], TIMEFRAMES.get(...), or a name that was given one of them."""
    if isinstance(node, ast.Name):
        return node.id in aliases
    if isinstance(node, ast.Subscript):
        return dotted(node.value).split(".")[-1] == "TIMEFRAMES"
    return isinstance(node, ast.Call) and dotted(node.func).split(".")[-2:] == ["TIMEFRAMES", "get"]


def aliases_of(tree):
    """(names given a timeframe length, names given the ledger)"""
    lengths, ledgers = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            for name, value in assigned(node):
                if value is None:
                    continue
                if timeframe_lookup(value):
                    lengths.add(name)
                if dotted(value).split(".")[-1] == "ledger":
                    ledgers.add(name)
    return lengths, ledgers


def nominal_length(node, aliases):
    """A product with a timeframe length in it: seconds turned into the milliseconds of a candle."""
    factors, todo = [], [node]
    while todo:
        part = todo.pop()
        if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Mult):
            todo += [part.left, part.right]
        else:
            factors.append(part)
    return any(timeframe_lookup(f, aliases) for f in factors)


def assigned(node):
    """(name, value) of every single target, tuples taken apart."""
    pairs = [(t, node.value) for t in (node.targets if isinstance(node, ast.Assign) else [node.target])]
    while pairs:
        target, value = pairs.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            values = value.elts if isinstance(value, (ast.Tuple, ast.List)) else [None] * len(target.elts)
            pairs += list(zip(target.elts, values))
        else:
            yield dotted(target).split(".")[-1], value


def names_a_fixed_temporary(node):
    called = dotted(node.func).split(".")[-1]
    return called in ("with_suffix", "with_name") and any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.endswith(".tmp")
        for argument in node.args for part in ast.walk(argument))


def check_sources(root):
    app = root / "server" / "app"
    for path in sorted(app.rglob("*.py")):
        rel, text = path.relative_to(app).as_posix(), path.read_text(encoding="utf-8")
        where = lambda line: "server/app/%s:%d" % (rel, line)  # noqa: E731
        for number, line in enumerate(text.splitlines(), 1):
            if "prewhite-hac-v3" in line and rel not in PREREGISTERED:
                yield "%s: prewhite-hac-v3 tanpa praregistrasi (calibration)" % where(number)
        tree = ast.parse(text)
        (aliases, ledgers), seen, used = aliases_of(tree), set(), {}
        for node, function, locked in walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and rel not in PREREGISTERED:
                for name, value in assigned(node):
                    if name == "CALIBRATED" and not (isinstance(value, ast.Constant) and value.value is False):
                        yield "%s: CALIBRATED harus False tanpa praregistrasi (calibration)" % where(node.lineno)
            product = isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult) and nominal_length(node, aliases)
            grown = isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Mult) \
                and (timeframe_lookup(node.value, aliases) or timeframe_lookup(node.target, aliases))
            if (product or grown) and node.lineno not in seen and rel not in ("aggregate.py", "sealing.py"):
                seen.add(node.lineno)
                used[function] = used.get(function, 0) + 1
                if used[function] > NOMINAL_OK.get((rel, function), (0,))[0]:
                    yield "%s: durasi nominal TIMEFRAMES di %s(); pakai bars['end'] atau sealing (duration)" % (
                        where(node.lineno), function)
            holds = locked or CALLER_HOLDS_THE_LOCK.get(function) == rel
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and SEAL_INSERT.search(node.value) \
                    and not holds:
                yield "%s: INSERT seal di luar seal_lock, di %s() (lock)" % (where(node.lineno), function)
            if not isinstance(node, ast.Call):
                continue
            called = dotted(node.func).split(".")
            if called[-1] == "write_partition" and not holds:
                yield "%s: write_partition di luar seal_lock, di %s() (lock)" % (where(node.lineno), function)
            helper = called[-1] in CALLER_HOLDS_THE_LOCK and len(called) > 1
            if helper and called[-1] == "freeze":
                helper = called[-2] == "ledger" or called[-2] in ledgers
            if helper and called[-1] == "_seal":
                helper = rel == "lab/ledger.py"  # Gate has a `_seal` of its own, which only reads
            if helper and not holds:
                yield "%s: %s() dipanggil tanpa seal_lock, di %s() (lock)" % (where(node.lineno), called[-1], function)
            if names_a_fixed_temporary(node):
                yield "%s: nama .tmp tetap dipakai dua penulis; pakai tempfile.mkstemp (tmp)" % where(node.lineno)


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
