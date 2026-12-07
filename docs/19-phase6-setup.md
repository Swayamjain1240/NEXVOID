# 19 — Phase 6 environment: what is installed, what is not

Phase 6 (docs, demo, README) is **not started**. This file records the state the machine was in
when phases 3–5 closed (checked at commit `19f2b39`, the commit that closed phase 5), so the
phase begins from checked facts instead of assumptions, and the gaps are named before they
become surprises mid-phase.

## Verified on this machine

| what | state | how it was checked |
|---|---|---|
| Python | 3.12.10 at `./.venv/Scripts/python.exe` | `-V`, then the full suite below |
| Tests | **256 pass**, `ruff check .` clean, 59 files under the 200-line ceiling | `python -m pytest`, `ruff check .`, `scripts/check_limits.py` |
| Shipped server | boots on `127.0.0.1:8000`, `/` serves `web/demo.html`, `/v1/healthz` answers, `/metrics` serves Prometheus text | `python -m atlas.cli --db … serve --host 127.0.0.1 --port 8000`, then `curl` on each route |
| Metrics stack | Prometheus 2.54.1 and Grafana 11.2.0 ran from portable Windows binaries against that server, scraping `127.0.0.1:8000/metrics` | `results/observability-m48.md` |
| Screenshot path | `docs/grafana.png` captured from Grafana on this machine | that report's `stack` block |
| Browser recording | the client can record a tab to WebM (5-minute cap) | `preview_recording_start` is available in this client |
| `pandoc` | present (anaconda's copy) | `command -v pandoc` |
| `node` / `npm` / `npx` | present | `command -v` |

## Missing, and what phase 6 does about it

| need | state | consequence |
|---|---|---|
| `make` | **not installed** | `make setup / ingest / serve / handover` cannot run here. They are one-line wrappers; phase 6 uses the Python commands below. The README's one-command claim still has to be honest about that (`docs/17-limitations.md` L13/L14 already bound the platform claims). |
| a PDF engine | no `pdflatex`, `xelatex`, `tectonic` or `wkhtmltopdf` | `pandoc` cannot produce the architecture PDF by itself. Options: install a TeX engine, or export the rendered HTML from the browser. |
| `ffmpeg` | absent | the tab recording stays WebM; there is no mp4 transcode. |

## Commands phase 6 will run (unchanged by the gaps)

```bash
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db ingest corpus/campus
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db serve --host 127.0.0.1 --port 8000
./.venv/Scripts/python.exe scripts/repro_clone.py      # the clean-clone handover, new stem
./.venv/Scripts/python.exe scripts/trace_sample.py     # results/trace.{json,md}
./.venv/Scripts/python.exe scripts/dashboard.py        # dashboard.html from results/*.json
```

## Deliberately not done here

- The clean-clone handover was **not** re-run: that is phase 6's first measurement, and
  `results/handover.md` still records an earlier commit, so a handover quotation at HEAD does
  not exist yet.
- README, demo video and the architecture PDF are untouched.
- `docs/02` §10 boxes 1–8 and 12–15 stay open; only the three that phase 5 closes (dashboard,
  trace waterfall, gate failure) are ticked.
