"""FR-27: the eval gate fails on a regression, not only prints "gate ok".

CI runs the gate on every push (`.github/workflows/ci.yml`), which exercises the pass path. A
control that has only ever passed is a claim, so this test runs the same command against a
baseline the current system cannot reach and requires exit code 1. The inflated copy is written to
pytest's temp directory; `results/baseline.json` is read, never modified, and no retrieval code is
sabotaged — the gate sees a number it can no longer reach, which is what a real regression is.

Both tests drive `python -m eval.run_eval --gate` as a subprocess, because the exit code of that
process is what reddens a CI step. Calling `run_gate` in-process would test a function, not the
command, and it would build the corpus index inside the test session for no gain.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_eval import GATE_RECALL_DROP  # noqa: E402

BASELINE = ROOT / "results" / "baseline.json"


def _gate(baseline: Path | None = None) -> subprocess.CompletedProcess:
    """Run the gate the way CI does: its own interpreter, from the project root."""
    command = [sys.executable, "-m", "eval.run_eval", "--gate"]
    if baseline is not None:
        command += ["--baseline", str(baseline)]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT)])
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, env=env)


def test_the_gate_passes_against_the_committed_baseline():
    """The shipped tree still reaches the numbers in `results/baseline.json`."""
    proc = _gate()
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_the_gate_fails_when_recall_is_out_of_reach(tmp_path):
    """A baseline above the measured recall must exit 1, which is what reddens CI."""
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    baseline["recall_at_10"] = round(
        min(1.0, baseline["recall_at_10"] + GATE_RECALL_DROP + 0.05), 4
    )
    inflated = tmp_path / "baseline-inflated.json"
    inflated.write_text(json.dumps(baseline), encoding="utf-8")

    proc = _gate(inflated)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "FAILED: recall@10 dropped" in proc.stdout
