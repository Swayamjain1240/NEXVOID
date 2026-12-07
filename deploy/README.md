# Atlas — the deploy stack

One image, one scrape config, one provisioned dashboard. Nothing here is hand-drawn in a UI:
the dashboard is `grafana/dashboards/atlas.json`, mounted read-only, and the panels query the
Prometheus text route the service serves (`GET /metrics`, M48).

```bash
docker compose -f deploy/docker-compose.yml up --build   # api :8000, prometheus :9090, grafana :3000
python -m atlas.cli --db data/atlas.db serve --host 127.0.0.1 --port 8000   # without Docker
```

| file | what it is |
|---|---|
| `Dockerfile` | python:3.12-slim, non-root uid 10001, database on `/data`, `HEALTHCHECK` on `/v1/healthz` |
| `docker-compose.yml` | api (ingest then serve) + Prometheus 2.54.1 + Grafana 11.2.0, loopback ports only |
| `prometheus.yml` | scrape `api:8000/metrics` every 5 s |
| `grafana/provisioning/` | Prometheus datasource (`uid: atlas-prom`) and the file provider |
| `grafana/dashboards/atlas.json` | eight panels: uptime, cache hit rate, shed rate, requests/s, p95 by route, in-flight, reload p95 |

## What is verified, and what is not

`tests/test_deploy.py` parses this dashboard and fails if any panel queries a series the service
does not export, if a panel points at a datasource this stack does not provision, if compose
loses one of the three services or the mounts, or if the image loses its non-root user or
healthcheck. That is a check on the *code* of the stack, and it runs in CI.

What it is not: a boot. The machine that wrote this stack had no Docker daemon running, so the
image was never built and the containers never started there; `results/observability-m48.md`
states exactly how the dashboard screenshot was taken instead. A first `up --build` on a host
with Docker is the remaining check.
