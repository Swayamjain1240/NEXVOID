"""The Prometheus surface: the text format's own rules, on a live scrape (M48, FR-20).

Two levels, because they fail differently. The unit tests pin the exposition format (a bad
label escape silently breaks a whole scrape) and the "absent is absent" rule. The live test
boots the shipped server, sends a request and reads the scrape back, so the route is tested as
Prometheus would use it rather than as a string function.
"""

from __future__ import annotations

import dataclasses
import re
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from atlas import exposition, status
from atlas.admission import Admission
from atlas.cache import AnswerCache
from atlas.config import SETTINGS
from atlas.metrics import METRICS
from atlas.server import ServerState, make_handler
from atlas.store import Store
from tests.conftest import MINI_CORPUS

LINE = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*(\{[^}]*\})? -?[0-9.e+-]+")


class _Stub:
    """The three collaborators `metrics_payload` reads, without a store or an index."""

    admission = Admission(limit=4, queue_limit=2, wait_ms=10.0)
    cache = AnswerCache(capacity=4)

    def reload_stats(self) -> dict:
        return {
            "count": 2,
            "threads": 1,
            "interval_ms": 1000.0,
            "p50_ms": None,  # no sample yet: must be skipped, never reported as zero
            "p95_ms": 1.5,
            "outcomes": {"revise": 1},
            "errors": {},
        }


def test_every_sample_line_matches_the_exposition_grammar():
    METRICS.reset()
    METRICS.record("GET /v1/ask", 200, 2.0)
    METRICS.record("GET /v1/ask", 503, 1.0)
    text = status.exposition_payload(_Stub()).decode("utf-8")
    for line in text.splitlines():
        if line and not line.startswith("#"):
            assert LINE.fullmatch(line), line
    assert "# TYPE atlas_requests_total counter" in text
    assert 'atlas_route_requests_total{route="GET /v1/ask"} 2' in text
    assert 'atlas_route_errors_total{route="GET /v1/ask"} 1' in text
    assert "atlas_cache_hit_rate" in text


def test_a_null_number_is_absent_rather_than_zero():
    METRICS.reset()
    text = status.exposition_payload(_Stub()).decode("utf-8")
    assert "None" not in text
    assert "\natlas_reload_p50_ms" not in text  # the HELP line still names the family
    assert "\natlas_reload_p95_ms 1.5" in text


def test_a_quote_in_a_label_is_escaped():
    routes = {'GET /weird"route': {"count": 1, "errors": 0, "latency": {}}}
    text = exposition.render({"routes": routes})
    assert 'route="GET /weird\\"route"' in text


def test_live_route_serves_the_counters_json_reports(tmp_path):
    db = tmp_path / "atlas-expo.db"
    store = Store(str(db))
    for name, content in MINI_CORPUS.items():
        doc = tmp_path / name
        doc.write_text(content, encoding="utf-8")
        tenant = "other" if name == "hostel-rules.md" else "campus"
        store.upsert_document(tenant_id=tenant, path=doc)
    store.close()
    state = ServerState(str(db), settings=dataclasses.replace(SETTINGS, confidence_theta=0.0))
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        METRICS.reset()
        with urllib.request.urlopen(f"{base}/v1/ask?q=attendance%20requirement", timeout=15) as r:
            assert r.status == 200
        with urllib.request.urlopen(f"{base}/metrics", timeout=15) as r:
            assert r.status == 200
            assert r.headers["Content-Type"].startswith("text/plain")
            text = r.read().decode("utf-8")
        assert 'atlas_route_requests_total{route="GET /v1/ask"} 1' in text
        assert 'atlas_route_requests_total' in text and 'route="GET /metrics"' not in text
        # the scrape itself is served, not counted before it is written
        with urllib.request.urlopen(f"{base}/metrics", timeout=15) as r:
            second = r.read().decode("utf-8")
        assert 'atlas_route_requests_total{route="GET /metrics"} 1' in second
    finally:
        server.shutdown()
        state.store.close()
        server.server_close()
