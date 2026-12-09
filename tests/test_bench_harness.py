"""The bench harnesses still patch what the served path actually calls.

QA found `bench/overload.py` dead at HEAD: it wrapped `atlas.handler.answer_query`, a name the
M25 cache refactor removed, so the overload run raised AttributeError before sending a request.
A harness that cannot start invalidates the report it produced, and nothing was watching it.
"""

from __future__ import annotations

import atlas.handler as handler_module
from bench import load_test
from bench.overload import pad_answers


def test_the_overload_harness_pads_the_served_call():
    """`pad_answers` must replace the function the handler looks up, not a retired alias."""
    original = handler_module.answer_with_cache
    try:
        pad_answers(1)
        assert handler_module.answer_with_cache is not original
        assert handler_module.answer_with_cache.__name__ == "padded"
    finally:
        handler_module.answer_with_cache = original


def test_a_dead_server_writes_a_failed_report_not_a_traceback(tmp_path, monkeypatch):
    """QA pointed the load test at a closed port: every request failed, p95 was None, and
    `write_report` raised TypeError instead of recording a FAIL."""
    monkeypatch.setattr(load_test, "RESULTS", tmp_path)
    payload = {
        "provenance": {"commit": "deadbeef"},
        "users": 2,
        "per_user": 2,
        "summary": {
            "ok_requests": 0, "failures": 4,
            "p50_ms": None, "p95_ms": None, "p99_ms": None, "rps": 0.0,
        },
    }
    load_test.write_report(payload)
    report = (tmp_path / "loadtest.md").read_text(encoding="utf-8")
    assert "no data" in report
    assert "**FAIL**" in report
