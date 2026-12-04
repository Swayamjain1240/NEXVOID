"""The floor report is rendered from the run set, never edited by hand (M34).

`bench/noise.py` writes both `results/noise-floor.json` and its Markdown, and every sentence
that quotes a floor is computed from the numbers in that JSON. These tests feed the writer small
fixture run sets and check the three branches a future session actually hits: a report rendered
where no 600 s repeat set exists yet, a 600 s set whose spread is *narrower* than the committed
one (so it cannot price a rotated comparison), and a pair whose delta clears the floor it is
measured against.

The third test also fixes a decision about `results/noise-floor.md`: the measured floor stays in
prose and is not a labelled column. A column beside "separates?" would read as the floor the
verdicts were made on, and that is the one thing this protocol says it is not.

`--resume` is checked both ways: a checkpoint written under another protocol (a different repeat
count, duration or user count) is refused instead of being continued, because those runs answer a
different question and their p95s do not belong in this set's spread; a checkpoint written under
this protocol is continued, its finished runs kept and only the missing repeats measured.

`--from-json` renders a checkpointed set with *its* protocol: the report says 600 s when the
set did, and an explicit `--seconds/--users/--repeats` that names a different set is refused
before anything is written, the same rule `--resume` applies to its checkpoint.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import pytest

from bench import noise

STEM = "noise-fixture"

PROVENANCE = {
    "platform": "fixture",
    "python": "3.12",
    "corpus": "corpus/fixture",
    "commit": "f1c7u4e",
    "regenerate_with": "python -m bench.noise",
}

# The host identity `provenance()` now records: two hosts differ in these fields, and a
# report's floor is a property of the host that measured it.
THIS_HOST = {**PROVENANCE, "host": "laptop-a", "cpu": "Fixture CPU", "cores": 8,
             "ram_gb": 16.0}
OTHER_HOST = {**PROVENANCE, "host": "desktop-b", "cpu": "Ryzen 9", "cores": 16,
              "ram_gb": 32.0}


def _arms(folder: Path, control: list[float], writer: list[float],
          pregrown: list[float]) -> None:
    """The nine committed runs, as `_committed_runs` reads them: one file per round."""
    for arm, values in (("control", control), ("writer", writer), ("pregrown", pregrown)):
        for number, value in enumerate(values, 1):
            path = folder / f"soak-{arm}-interleaved-cow-r{number}.json"
            path.write_text(json.dumps({"row": {"p95_ms": value}}), encoding="utf-8")


def _measured(folder: Path, sd: float, runs: int = 5) -> None:
    """The 600 s repeat set, as `_measured_long` reads it: only its spread is used."""
    path = folder / "noise-floor-600-continuous.json"
    path.write_text(json.dumps({"stats": {"sd": sd, "runs": runs}}), encoding="utf-8")


def _short(folder: Path, *, sd: float, runs: int, provenance: dict) -> None:
    """The committed 300 s set, as `_committed_short` reads it and as a report quotes it."""
    (folder / "noise-floor.json").write_text(json.dumps({
        "provenance": provenance,
        "protocol": {"repeats": runs, "seconds": 300.0, "users": 10, "arm": "control"},
        "stats": {"sd": sd, "runs": runs},
    }), encoding="utf-8")


def _runs(p95: list[float]) -> list[dict]:
    return [
        {
            "requests": 1_000,
            "served": 1_000,
            "shed": 0,
            "failures": 0,
            "p50_ms": value / 2.0,
            "p95_ms": value,
            "p99_ms": value * 1.25,
            "rps": 900.0 - number,
            "samples": 1_000,
            "bootstrap": [value - 0.1, value, value + 0.1],
        }
        for number, value in enumerate(p95)
    ]


def _stats(p95: list[float]) -> dict:
    return {
        "median": statistics.median(p95),
        "sd": statistics.stdev(p95),
        "min": min(p95),
        "max": max(p95),
        "range": max(p95) - min(p95),
        "session_ci": [min(p95), max(p95)],
        "rps": [900.0] * len(p95),
    }


def _render(monkeypatch, folder: Path, p95: list[float], *, seconds: float = 300.0,
            provenance: dict | None = None):
    monkeypatch.setattr(noise, "RESULTS", folder)
    protocol = {"repeats": len(p95), "seconds": seconds, "users": 10,
                "arm": "control", "cache": "off", "think_ms": 0}
    noise.write_report(_runs(p95), _stats(p95), protocol=protocol, stem=STEM,
                       measured_provenance=PROVENANCE if provenance is None else provenance)
    report = (folder / f"{STEM}.md").read_text(encoding="utf-8")
    payload = json.loads((folder / f"{STEM}.json").read_text(encoding="utf-8"))
    return report, payload


def test_report_without_a_600_s_set_prices_only_its_own_floor(tmp_path, monkeypatch):
    """No 600 s set in the tree: the report says so instead of borrowing a number."""
    _arms(tmp_path, [20.0, 20.5, 21.0], [20.2, 20.7, 21.2], [20.4, 20.9, 21.4])
    report, payload = _render(monkeypatch, tmp_path, [20.1, 20.6, 21.1, 21.6, 22.1])

    assert "No 600 s repeat set is in the tree" in report
    assert "| floor (3 runs) |" in report
    assert "| floor, as committed |" not in report
    assert payload["measured_long"] is None
    assert all("mde_measured" not in row for row in payload["committed"]["rows"])
    assert f"commit `{PROVENANCE['commit']}`" in report


def test_report_keeps_an_incompatible_measured_floor_out_of_the_table(tmp_path, monkeypatch):
    """A narrower 600 s floor is another protocol's: quoted in prose, never a column."""
    _arms(tmp_path, [20.0, 30.0, 25.0], [22.0, 32.0, 27.0], [24.0, 34.0, 29.0])
    _measured(tmp_path, 0.5)
    report, payload = _render(monkeypatch, tmp_path, [20.1, 20.6, 21.1, 21.6, 22.1])

    measured_mde = noise.resolve(0.5, 3)[0]
    rows = payload["committed"]["rows"]
    assert rows[0]["measured_applies"] is False
    assert payload["measured_long"]["sd"] == 0.5
    assert payload["measured_long"]["mde3"] == round(measured_mde, 3)
    assert f"The measured floor is **{measured_mde:.2f} ms**, and it does not price these pairs" \
        in report
    assert "**The two spreads are different quantities.**" in report
    assert f"{5.0 / 0.5:.1f}x wider" in report
    assert "cannot price a rotated comparison" in report
    # The measured floor is prose only: a column here would look like the floor of the verdicts.
    assert "| floor, as committed |" not in report


def test_report_calls_every_pair_that_clears_the_floor(tmp_path, monkeypatch):
    """A delta above the floor is called, and the withdrawn split is restated."""
    _arms(tmp_path, [20.0, 20.1, 20.2], [200.0, 200.1, 200.2], [50.0, 50.1, 50.2])
    report, payload = _render(monkeypatch, tmp_path, [20.1, 20.6, 21.1, 21.6, 22.1])

    rows = payload["committed"]["rows"]
    assert [row["separates"] for row in rows] == [True, True, True]
    assert "**The withdrawal is no longer supported.**" in report
    assert "writer - control +180.00 ms" in report
    assert "| writer - control (10 min, 3 rounds each) | +180.00 ms |" in report
    assert "| no |" not in report.split("## Which of the committed comparisons")[1].split(
        "Reading the other committed comparisons")[0]


def _checkpoint(folder: Path, *, p95: list[float], seconds: float, users: int,
                 repeats: int | None = None) -> Path:
    """A run set as `--from-json` reads it: the runs plus the protocol they answer."""
    path = folder / "noise-checkpoint.json"
    path.write_text(json.dumps({
        "provenance": PROVENANCE,
        "protocol": {"repeats": len(p95) if repeats is None else repeats,
                     "seconds": seconds, "users": users},
        "runs": _runs(p95),
    }), encoding="utf-8")
    return path


def _main(monkeypatch, folder: Path, argv: list[str]) -> int:
    monkeypatch.setattr(noise, "RESULTS", folder)
    monkeypatch.setattr(sys, "argv", ["noise", *argv])
    return noise.main()


def test_from_json_renders_the_run_sets_own_protocol(tmp_path, monkeypatch, capsys):
    """A rendered run set is a 600 s set, not this invocation's 300 s default."""
    _arms(tmp_path, [20.0, 20.5, 21.0], [20.2, 20.7, 21.2], [20.4, 20.9, 21.4])
    _measured(tmp_path, 0.59)
    checkpoint = _checkpoint(tmp_path, p95=[20.1, 20.6, 21.1, 21.6, 22.1],
                             seconds=600.0, users=10)

    code = _main(monkeypatch, tmp_path,
                 ["--from-json", str(checkpoint), "--out", STEM])

    assert code == 0
    assert f"written: results/{STEM}.md" in capsys.readouterr().out
    report = (tmp_path / f"{STEM}.md").read_text(encoding="utf-8")
    payload = json.loads((tmp_path / f"{STEM}.json").read_text(encoding="utf-8"))
    # The protocol is the set's, not the CLI defaults for a fresh measurement.
    assert payload["protocol"] == {"repeats": 5, "seconds": 600.0, "users": 10,
                                  "arm": "control", "cache": "off", "think_ms": 0}
    assert "--seconds 600" in report
    assert "--seconds 300" not in report
    assert payload["provenance"]["commit"] == PROVENANCE["commit"]


def test_from_json_refuses_a_flag_that_names_another_run_set(tmp_path, monkeypatch):
    """An explicit flag that disagrees with the run set is refused, not overridden."""
    checkpoint = _checkpoint(tmp_path, p95=[20.1, 20.6, 21.1], seconds=600.0, users=10)

    with pytest.raises(SystemExit) as refused:
        _main(monkeypatch, tmp_path,
              ["--from-json", str(checkpoint), "--seconds", "300"])

    assert "checkpointed at 600.0, not 300.0 (--seconds)" in str(refused.value)
    assert not (tmp_path / f"{STEM}.md").exists()


def test_resume_refuses_a_checkpoint_from_another_protocol(tmp_path):
    """A checkpoint answers one protocol; resuming it under another would merge two sets."""
    partial = tmp_path / "noise-fixture.partial.json"
    kept = {"repeats": 5, "seconds": 300.0, "users": 50}
    partial.write_text(json.dumps({"protocol": kept, "runs": []}), encoding="utf-8")

    with pytest.raises(SystemExit) as refused:
        noise.measure(repeats=5, seconds=300.0, users=10, partial=partial)

    message = str(refused.value)
    assert "checkpointed under" in message
    assert "'users': 50" in message
    # Refused before running anything, so the checkpoint is left exactly as it was.
    assert json.loads(partial.read_text(encoding="utf-8"))["protocol"] == kept


def test_resume_continues_a_checkpoint_from_the_same_protocol(tmp_path, monkeypatch):
    """Same protocol: the kept run is reused and only the missing repeat is measured."""
    kept = _runs([22.0])[0]
    partial = tmp_path / "noise-fixture.partial.json"
    partial.write_text(json.dumps({
        "protocol": {"repeats": 2, "seconds": 300.0, "users": 10},
        "runs": [kept],
    }), encoding="utf-8")

    loads: list[tuple[int, float, bool]] = []

    class _Quiet:
        def shutdown(self) -> None:
            pass

        def server_close(self) -> None:
            pass

        def close(self) -> None:
            pass

    def fake_load(url, questions, *, users, seconds, return_values):
        loads.append((users, seconds, return_values))
        return {**_runs([25.0])[0], "values": [1.0, 2.0, 3.0]}

    monkeypatch.setattr(noise, "build_database", lambda db: None)
    monkeypatch.setattr(noise, "boot", lambda db: (_Quiet(), 1234, _Quiet()))
    monkeypatch.setattr(noise, "run_load", fake_load)

    runs, stats = noise.measure(repeats=2, seconds=300.0, users=10, partial=partial)

    # Not refused: the kept run comes back unchanged, and one repeat measured it once.
    assert runs[0] == kept
    assert [run["p95_ms"] for run in runs] == [22.0, 25.0]
    assert stats["runs"] == 2
    assert loads == [(10, 300.0, True)]
    checkpoint = json.loads(partial.read_text(encoding="utf-8"))
    assert checkpoint["protocol"] == {"repeats": 2, "seconds": 300.0, "users": 10}
    assert [run["p95_ms"] for run in checkpoint["runs"]] == [22.0, 25.0]


def test_report_from_a_second_host_does_not_borrow_this_laptops_floor(tmp_path, monkeypatch):
    """A 600 s set from another machine renders its own host and refuses this host's floor."""
    _arms(tmp_path, [20.0, 20.5, 21.0], [20.2, 20.7, 21.2], [20.4, 20.9, 21.4])
    _short(tmp_path, sd=0.28, runs=5, provenance=THIS_HOST)
    report, payload = _render(monkeypatch, tmp_path, [20.1, 20.6, 21.1, 21.6, 22.1],
                              seconds=600.0, provenance=OTHER_HOST)

    # The header names the machine that measured the set, never this laptop.
    assert "Host: desktop-b · Ryzen 9 · 16 cores · 32.0 GB RAM" in report
    assert "Host: laptop-a" not in report
    # The 300 s floor belongs to the other host, so it is not quoted as this one's.
    assert "that set was measured on laptop-a, not this one" in report
    assert "does not transfer to this one" in report
    assert "0.73" not in report
    assert "the 300 s floor of 0.40 ms" not in report
    # The protocol is the run set's, not the CLI default.
    assert payload["protocol"]["seconds"] == 600.0
    assert "--seconds 600" in report


def test_report_prices_constants_from_the_committed_300_s_set(tmp_path, monkeypatch):
    """Same host: the ratio and floor are read from the committed set, not typed in."""
    _arms(tmp_path, [20.0, 20.5, 21.0], [20.2, 20.7, 21.2], [20.4, 20.9, 21.4])
    _short(tmp_path, sd=0.50, runs=5, provenance=THIS_HOST)
    report, payload = _render(monkeypatch, tmp_path, [20.1, 20.6, 21.1, 21.6, 22.1],
                              seconds=600.0, provenance=THIS_HOST)

    # 0.50 ms over five runs is a 0.73 ms 3-run floor; this set's sd is 0.79 ms (2x).
    assert "Host: laptop-a · Fixture CPU · 8 cores · 16.0 GB RAM" in report
    assert "2x the committed 300 s floor of 0.73 ms on this host" in report
    assert "**0.73 ms** for 5 runs" in report
    assert "0.28" not in report
    assert "the 300 s floor of 0.40 ms" not in report
    assert payload["protocol"]["seconds"] == 600.0
