"""scripts/check_invariants.py: every way around a rule that a review has found stays a finding."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_invariants", ROOT / "scripts" / "check_invariants.py")
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)


def findings(tmp_path, source, name="lab/extra.py"):
    path = tmp_path / "server" / "app" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return list(lint.check_sources(tmp_path))


@pytest.mark.parametrize("source", [
    "CALIBRATED = True\n",
    "CALIBRATED, X = True, 1\n",
    "METHOD = 'prewhite-hac-v3'\n",
    "def f(t):\n    return t + TIMEFRAMES['D1'] * 1000\n",
    "def f(t):\n    return TIMEFRAMES[t] * MS\n",
    "def f(t):\n    return TIMEFRAMES.get(t) * 1000\n",
    "def f(t):\n    step = TIMEFRAMES[t]\n    return step * 1000\n",
    "def f(target):\n    return target.with_suffix('.tmp')\n",
    "def f(target):\n    return target.with_name(target.name + '.tmp')\n",
    "def f(db):\n    db.execute('INSERT INTO lab_seals VALUES (?)')\n",
    "def f(db):\n    db.execute('REPLACE INTO seals VALUES (?)')\n",
    "def f(db):\n    db.execute('INSERT OR IGNORE INTO seals VALUES (?)')\n",
    "def f(self):\n    self.lab._frozen('x')\n",
    "def f(self):\n    self.lab.ledger.freeze('x', {})\n",
    "def f(data):\n    data.write_partition(1, 2, 3)\n",
    "def f(x, db):\n    with x.lock():\n        db.execute('INSERT INTO seals VALUES (?)')\n",
    "def f(store, db):\n    with store.seal_lock():\n        def later():\n            db.execute('INSERT INTO seals VALUES (?)')\n",
    "def f(t):\n    step: int = TIMEFRAMES[t]\n    return step * 1000\n",
    "def f(t):\n    step, other = TIMEFRAMES[t], 1\n    return step * 1000\n",
    "def f(t, x):\n    x *= TIMEFRAMES[t]\n    return x\n",
    "def f(t):\n    s = TIMEFRAMES[t]\n    s *= 1000\n    return s\n",
    "def f(self):\n    led = self.ledger\n    led.freeze('x', {})\n",
])
def test_a_regression_is_a_finding(tmp_path, source):
    assert findings(tmp_path, source)


@pytest.mark.parametrize("source", [
    "CALIBRATED = False\n",
    "def f(bars):\n    return bars['end']\n",
    "def f(folder):\n    return tempfile.mkstemp(suffix='.tmp', dir=folder)\n",
    "def f(store, db):\n    with store.seal_lock():\n        db.execute('INSERT INTO seals VALUES (?)')\n",
    "def f(self, data):\n    self.freeze(data)\n",
])
def test_the_allowed_forms_pass(tmp_path, source):
    assert findings(tmp_path, source) == []


def test_one_more_use_in_an_allowed_function_is_a_finding(tmp_path):
    one = "def create_study(tf):\n    a = TIMEFRAMES[tf] * 1000\n"
    assert findings(tmp_path, one, "main.py") == []
    assert len(findings(tmp_path, one + "    b = TIMEFRAMES[tf] * 1000\n", "main.py")) == 1


def test_the_repository_passes():
    assert list(lint.check_sources(ROOT)) == []
