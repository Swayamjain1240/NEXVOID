"""The dashboard is a claim: every panel on the page has a report behind it.

`docs/16` clause 5 of the hand-over checklist was false for four tags because the page
kept claiming "the whole system on one page" while fifteen reports had no panel. A missing
report does not crash the generator — it renders as "not run", which is honest on the page
and easy to miss in review. So the check lives here: the spec list is the contract, and a
source that disappears fails the suite instead of quietly emptying a panel.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"

sys.path.insert(0, str(ROOT / "scripts"))

import dashboard  # noqa: E402
import dashboard_panels  # noqa: E402


def test_every_panel_source_is_in_results() -> None:
    absent = [name for name in dashboard.SOURCES if not (RESULTS / name).exists()]
    assert not absent, f"panels cite reports that are not in results/: {absent}"


def test_every_m21_report_has_a_spec() -> None:
    """The fifteen scheduled in docs/16 clause 5, by name, not by count."""
    scheduled = {
        "temporal.json", "perf-m22.json", "cache.json", "workers.json", "scale.json",
        "scale-m39.json", "scale-m43.json", "compact.json", "memory.json",
        "copy-rows-paired.json", "load-rows.json", "api_contract.json", "determinism.json",
        "tenancy.json", "observability-m48.json",
    }
    declared = {spec["file"] for spec in dashboard_panels.SPECS}
    assert scheduled <= declared, f"no panel declared for: {sorted(scheduled - declared)}"


def test_the_generated_page_carries_every_panel(tmp_path, monkeypatch) -> None:
    target = tmp_path / "dashboard.html"
    monkeypatch.setattr(dashboard, "OUTPUT", target)
    assert dashboard.main() == 0
    html = target.read_text(encoding="utf-8")
    for spec in dashboard_panels.SPECS:
        assert f"results/{spec['file']}" in html, f"no panel renders {spec['file']}"
        assert spec["title"] in html, f"panel title missing: {spec['title']}"
    assert "not run" not in html, "a panel rendered as missing on the committed tree"


def test_a_missing_report_is_named_not_silent(tmp_path) -> None:
    """The failing case: an empty results dir must name every source it lacks."""
    absent = dashboard_panels.missing(tmp_path)
    assert absent == [spec["file"] for spec in dashboard_panels.SPECS]
    first = dashboard_panels.sections(tmp_path)[0]
    assert "not run" in first and "results/" in first


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, "not reported"), (True, "yes"), (False, "no"), (0.9000, "0.900"),
     (1.0, "1.000"), (0.0, "0.000"), (22.52, "22.52"), (2924.0, "2924.0"),
     ([], "0"), (3, "3")],
)
def test_formatting_never_hides_an_absence(value, expected) -> None:
    assert dashboard_panels.fmt(value) == expected
