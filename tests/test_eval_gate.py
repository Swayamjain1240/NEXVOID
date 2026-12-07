"""FR-27: the eval gate fails on a regression, not only prints "gate ok".

CI runs the gate on every push (`.github/workflows/ci.yml`), which exercises the pass path. A
control that has only ever passed is a claim, so this test drives the same comparison against a
baseline the current system cannot reach and requires exit code 1. The inflated copy is written to
pytest's temp directory; `results/baseline.json` is read, never modified, and no retrieval code is
sabotaged — the gate sees a number it can no longer reach, which is what a real regression is.

The gate re-runs hybrid retrieval over the frozen set, so these two tests cost about one gate run
each. They are the reason `make ci` fails when the gate stops failing.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_eval import GATE_RECALL_DROP, run_gate  # noqa: E402

BASELINE = ROOT / "results" / "baseline.json"


def test_the_gate_passes_against_the_committed_baseline():
    """The shipped tree still reaches the numbers in `results/baseline.json`."""
    assert run_gate() == 0


def test_the_gate_fails_when_recall_is_out_of_reach(tmp_path):
    """A baseline above the measured recall must exit non-zero, which is what reddens CI."""
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    baseline["recall_at_10"] = round(
        min(1.0, baseline["recall_at_10"] + GATE_RECALL_DROP + 0.05), 4
    )
    inflated = tmp_path / "baseline-inflated.json"
    inflated.write_text(json.dumps(baseline), encoding="utf-8")

    assert run_gate(inflated) == 1
