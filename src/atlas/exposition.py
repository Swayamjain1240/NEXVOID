"""Prometheus text exposition of the snapshot `/v1/metrics` already publishes (FR-20, M48).

`/v1/metrics` is JSON because the demo page and the contract probe read it, and Prometheus
cannot. This module renders the *same* payload in the text exposition format, so the deploy
stack in `deploy/` graphs what this process actually served rather than a second set of numbers
collected somewhere else.

Three rules, inherited from `metrics.py`:

- **No request content.** The only labels are a route (`GET /v1/ask`), a reload outcome and an
  error class - all fixed vocabularies. A query, a tenant and a trace id never reach a label
  (NFR-11).
- **No invented series.** A key the payload does not carry is skipped, never defaulted to zero,
  so an unmeasured counter cannot read as "no traffic".
- **Bounded cardinality.** Six route labels exist in the handler and the reload vocabulary is a
  small fixed set, so a scrape's label space cannot grow with traffic.
"""

from __future__ import annotations

_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n"}

LATENCY = (
    ("mean_ms", "atlas_route_latency_mean_ms", "Mean request time on this route, milliseconds."),
    ("p50_ms", "atlas_route_latency_p50_ms", "Median request time on this route, milliseconds."),
    ("p95_ms", "atlas_route_latency_p95_ms", "95th percentile request time, milliseconds."),
    ("max_ms", "atlas_route_latency_max_ms", "Slowest request in the window, milliseconds."),
)


def _escape(value: object) -> str:
    """Label values are escaped, never quoted raw: one unescaped `"` breaks the whole scrape."""
    return "".join(_ESCAPES.get(char, char) for char in str(value))


def _number(value: object) -> str:
    """Booleans become counters; floats keep six significant figures and exponent notation."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    return f"{float(value):.6g}"


def _sample(labels: dict[str, str]) -> str:
    if not labels:
        return ""
    inner = ",".join(f'{name}="{_escape(value)}"' for name, value in labels.items())
    return "{" + inner + "}"


def _block(
    name: str, kind: str, text: str, samples: list[tuple[dict[str, str], object]]
) -> list[str]:
    """One metric family: HELP, TYPE, then a line per sample that exists."""
    rows = [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]
    rows.extend(
        f"{name}{_sample(labels)} {_number(value)}"
        for labels, value in samples
        if value is not None
    )
    return rows


def render(payload: dict) -> str:
    """One scrape: process totals, then routes, then capacity, then the reload path."""
    rows: list[str] = []
    rows += _block(
        "atlas_uptime_seconds", "gauge", "Seconds since this process started.",
        [({}, payload.get("uptime_s"))],
    )
    rows += _block(
        "atlas_requests_total", "counter", "Requests served since this process started.",
        [({}, payload.get("requests"))],
    )
    rows += _block(
        "atlas_errors_total", "counter", "Requests that ended in a status of 400 or above.",
        [({}, payload.get("errors"))],
    )
    rows += _block(
        "atlas_latency_window", "gauge", "Requests each route's latency summary covers.",
        [({}, payload.get("window"))],
    )

    routes = payload.get("routes") or {}
    rows += _block(
        "atlas_route_requests_total", "counter", "Requests this route served.",
        [({"route": route}, entry.get("count")) for route, entry in routes.items()],
    )
    rows += _block(
        "atlas_route_errors_total", "counter", "Errors this route returned.",
        [({"route": route}, entry.get("errors")) for route, entry in routes.items()],
    )
    for key, name, text in LATENCY:
        rows += _block(
            name, "gauge", text,
            [
                ({"route": route}, (entry.get("latency") or {}).get(key))
                for route, entry in routes.items()
            ],
        )

    admission = payload.get("admission") or {}
    rows += _block(
        "atlas_admission_inflight", "gauge", "Answers being served right now.",
        [({}, admission.get("inflight"))],
    )
    rows += _block(
        "atlas_admission_waiting", "gauge", "Answers waiting for a slot.",
        [({}, admission.get("waiting"))],
    )
    rows += _block(
        "atlas_admission_limit", "gauge", "Concurrent answer slots this process admits.",
        [({}, admission.get("limit"))],
    )
    rows += _block(
        "atlas_admission_admitted_total", "counter", "Answers admitted to a slot.",
        [({}, admission.get("admitted"))],
    )
    rows += _block(
        "atlas_admission_rejected_total", "counter", "Answers shed with 503 OVERLOADED.",
        [({}, admission.get("rejected"))],
    )
    rows += _block(
        "atlas_admission_reject_rate", "gauge", "Share of offers that were shed.",
        [({}, admission.get("reject_rate"))],
    )

    cache = payload.get("cache") or {}
    rows += _block(
        "atlas_cache_entries", "gauge", "Answers held in the exact cache.",
        [({}, cache.get("size"))],
    )
    rows += _block(
        "atlas_cache_capacity", "gauge", "Bound of the exact cache.",
        [({}, cache.get("capacity"))],
    )
    rows += _block(
        "atlas_cache_hits_total", "counter", "Answers served from the cache.",
        [({}, cache.get("hits"))],
    )
    rows += _block(
        "atlas_cache_misses_total", "counter", "Answers the cache could not serve.",
        [({}, cache.get("misses"))],
    )
    rows += _block(
        "atlas_cache_evictions_total", "counter", "Entries evicted by the bound.",
        [({}, cache.get("evictions"))],
    )
    rows += _block(
        "atlas_cache_hit_rate", "gauge", "Hits over hits plus misses.",
        [({}, cache.get("hit_rate"))],
    )

    reload = payload.get("reload") or {}
    rows += _block(
        "atlas_reload_checks_total", "counter", "Corpus version checks run.",
        [({}, reload.get("count"))],
    )
    rows += _block(
        "atlas_reload_threads", "gauge", "Checker threads alive, one per busy tenant.",
        [({}, reload.get("threads"))],
    )
    rows += _block(
        "atlas_reload_interval_ms", "gauge", "Checker period, milliseconds.",
        [({}, reload.get("interval_ms"))],
    )
    rows += _block(
        "atlas_reload_p50_ms", "gauge", "Median check cost, milliseconds.",
        [({}, reload.get("p50_ms"))],
    )
    rows += _block(
        "atlas_reload_p95_ms", "gauge", "95th percentile check cost, milliseconds.",
        [({}, reload.get("p95_ms"))],
    )
    rows += _block(
        "atlas_reload_outcomes_total", "counter", "Reload outcomes by kind.",
        [({"outcome": name}, count) for name, count in (reload.get("outcomes") or {}).items()],
    )
    rows += _block(
        "atlas_reload_errors_total", "counter", "Checker failures by class.",
        [({"error": name}, count) for name, count in (reload.get("errors") or {}).items()],
    )
    return "\n".join(rows) + "\n"
