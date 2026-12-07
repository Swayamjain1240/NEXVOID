"""The deploy stack is code: it cannot graph a series the service does not export (M48).

These are static checks on purpose. A test that needed a Docker daemon would be a test that
never runs in CI, so what is asserted here is the parts a reviewer would otherwise have to
verify by eye: the dashboard's queries exist, its datasource is the one the stack provisions,
compose still runs the three services with the mounts they need, and the image still drops to a
non-root user and declares a healthcheck.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from atlas import exposition

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
SERIES = re.compile(r"\b(atlas_[a-z0-9_]+)\b")


def _dashboard() -> dict:
    return json.loads((DEPLOY / "grafana" / "dashboards" / "atlas.json").read_text("utf-8"))


def _sample_payload() -> dict:
    """Every family the payload can carry, so an exported name is not missing by accident."""
    latency = {"count": 1, "mean_ms": 1.0, "p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0}
    return {
        "uptime_s": 1.0,
        "requests": 1,
        "errors": 0,
        "window": 1000,
        "routes": {"GET /v1/ask": {"count": 1, "errors": 0, "latency": latency}},
        "admission": {
            "limit": 32, "queue_limit": 8, "wait_ms": 100.0, "inflight": 0, "waiting": 0,
            "admitted": 1, "rejected": 0, "reject_rate": 0.0,
        },
        "cache": {
            "capacity": 256, "size": 1, "hits": 1, "misses": 0, "hit_rate": 1.0, "evictions": 0,
        },
        "reload": {
            "count": 1, "threads": 1, "interval_ms": 1000.0, "p50_ms": 1.0, "p95_ms": 1.0,
            "outcomes": {"revise": 1}, "errors": {},
        },
    }


def test_every_panel_queries_a_series_the_service_exports():
    exported = set(SERIES.findall(exposition.render(_sample_payload())))
    exprs = [
        target["expr"] for panel in _dashboard()["panels"] for target in panel.get("targets", [])
    ]
    assert exprs, "the dashboard has no queries"
    used = {name for expr in exprs for name in SERIES.findall(expr)}
    assert used <= exported, f"dashboard queries unexported series: {sorted(used - exported)}"


def test_panels_point_at_the_datasource_the_stack_provisions():
    path = DEPLOY / "grafana" / "provisioning" / "datasources" / "prometheus.yml"
    source = path.read_text("utf-8")
    uid = re.search(r"uid:\s*(\S+)", source)
    assert uid, "the datasource has no stable uid, so a dashboard cannot reference it"
    used = {panel["datasource"]["uid"] for panel in _dashboard()["panels"]}
    assert used == {uid.group(1)}


def test_compose_runs_all_three_services_with_their_config_mounted():
    compose = (DEPLOY / "docker-compose.yml").read_text("utf-8")
    for service in ("\n  api:", "\n  prometheus:", "\n  grafana:"):
        assert service in compose, f"compose lost the{service.strip()!r} service"
    assert "./prometheus.yml:/etc/prometheus/prometheus.yml" in compose
    assert "./grafana/dashboards:/var/lib/grafana/dashboards" in compose
    assert "./grafana/provisioning:/etc/grafana/provisioning" in compose


def test_the_image_is_non_root_and_checks_its_own_liveness():
    dockerfile = (DEPLOY / "Dockerfile").read_text("utf-8")
    assert re.search(r"^USER (?!root)", dockerfile, re.MULTILINE), "the image runs as root"
    assert "HEALTHCHECK" in dockerfile and "EXPOSE 8000" in dockerfile
    assert "/v1/healthz" in dockerfile, "the healthcheck must hit the documented liveness route"


def test_the_scrape_target_is_the_text_route_this_service_serves():
    config = (DEPLOY / "prometheus.yml").read_text("utf-8")
    assert "metrics_path: /metrics" in config
    assert "api:8000" in config
