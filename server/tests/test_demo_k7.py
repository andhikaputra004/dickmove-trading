"""K7: the demo script runs the whole flow end to end on synthetic data and every step passes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_demo_k7_runs_end_to_end(capsys):
    import demo_k7
    demo_k7.STEPS.clear()
    assert demo_k7.main() == 0
    out = capsys.readouterr().out
    assert "GAGAL" not in out and "evaluasi kedua → 409" in out
