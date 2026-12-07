# Observability — the numbers on the dashboard come from the process (M48)

Command: `python scripts/obs_report.py --out observability-m48` · commit `237131d` · platform: Windows-11-10.0.26300-SP0

The server was booted on the shipped settings (answer cache on) over a fresh ingest of
the frozen corpus, sent the traffic below, and then read back through both surfaces:
`/v1/metrics` (JSON, what the demo page and the contract probe use) and `/metrics`
(Prometheus text, what `deploy/prometheus.yml` scrapes).

## Traffic served

| case | requests | modes | statuses |
|---|---|---|---|
| answerable | 6 | hybrid | 200 |
| unanswerable | 3 | hybrid | 200 |
| blocked | 1 | blocked | 200 |
| malformed | 1 | - | 400 |

Total 11 requests; 7 refused, 1 blocked by the guard, 1 malformed.

## What the process reported

| measurement | value |
|---|---|
| requests counted | 11 |
| errors counted (status >= 400) | 1 |
| latency window | 1000 requests per route |
| cache hits / misses | 3 / 8 (hit rate 0.27) |
| admission admitted / rejected | 11 / 0 |
| reload checks on the request thread | 0 (off-path since M31) |

| route | requests | errors | p50 ms | p95 ms | max ms |
|---|---|---|---|---|---|
| GET /v1/ask | 11 | 1 | 0.92 | 2.282 | 46.98 |

## The scrape surface

`89` lines of exposition text, `31` series, `25` metric families exported:

```
atlas_admission_admitted_total
atlas_admission_inflight
atlas_admission_limit
atlas_admission_reject_rate
atlas_admission_rejected_total
atlas_admission_waiting
atlas_cache_capacity
atlas_cache_entries
atlas_cache_evictions_total
atlas_cache_hit_rate
atlas_cache_hits_total
atlas_cache_misses_total
atlas_errors_total
atlas_latency_window
atlas_reload_checks_total
atlas_reload_interval_ms
atlas_reload_threads
atlas_requests_total
atlas_route_errors_total
atlas_route_latency_max_ms
atlas_route_latency_mean_ms
atlas_route_latency_p50_ms
atlas_route_latency_p95_ms
atlas_route_requests_total
atlas_uptime_seconds
```

## The committed dashboard

`deploy/grafana/dashboards/atlas.json` — 8 panels, 10 queries.
Every series a panel asks for appears in the export above (0 missing).

| series the dashboard queries |
|---|
| `atlas_admission_inflight` |
| `atlas_admission_reject_rate` |
| `atlas_admission_waiting` |
| `atlas_cache_hit_rate` |
| `atlas_reload_checks_total` |
| `atlas_reload_threads` |
| `atlas_requests_total` |
| `atlas_route_latency_p95_ms` |
| `atlas_route_requests_total` |
| `atlas_uptime_seconds` |

## The running stack (not this process)

- Prometheus scrapes `http://127.0.0.1:8000/metrics` (job `atlas`): **up**
- Prometheus holds **46 `atlas_*` series**.
- Grafana 11.2.0 serves `Atlas — service` with 8 panels (database: ok).
- Screenshot of that dashboard: `docs/grafana.png`.

## Reading it honestly

- Every number above is this process's own counter, read over HTTP; none was typed in.
- `/v1/metrics` and `/metrics` are the same snapshot in two encodings, so they cannot
  disagree — the report checks the text parses and the dashboard's names resolve, not
  that two independent measurements match.
- Metrics are **per process** (NFR-03, `docs/17-limitations.md` L13). With worker
  processes behind one port, a scrape sees whichever worker answered it.
- The Grafana panels are gauges and `rate()` over counters, not histograms: the
  service keeps a fixed window per route rather than a bucket set, so a percentile is
  the window's percentile, which is what `results/bench.md` also reports.
- A scrape is itself a request, so `GET /metrics` appears on the panels at the scrape
  interval (`deploy/prometheus.yml`: 5 s). A live stack therefore shows more traffic on
  that route than a person generates - the number is real, and it is the scraper's.
