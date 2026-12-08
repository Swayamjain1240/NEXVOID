# 19 — Phase 6 environment: what is installed, what is not

Phase 6 (docs, demo, README) **closed at C4**, `79fd9a4`. The rest of this file records the state the
machine was in when phases 3–5 closed, kept because every gap it names decided how an artefact
was built. The check was made at commit `19f2b39`, the commit that closed phase 5, so the phase
began from checked facts instead of assumptions and the gaps were named before they became
surprises mid-phase.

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

## Plan and order (decided at `41e9123`, nothing below has been run)

Four commits, per the phase rule in ATL-PLAN-001 §11: **measure → build the artefact → build the
other artefact → narrate and close.** None of them touches retrieval, the gate, the API or the
schemas, so every committed number stays valid and each commit is green on its own.

| # | Commit | Work | Exit check |
|---|---|---|---|
| **C1** | `M49 · FR-28 · the handover is re-proved on the tree being handed over` | `scripts/repro_clone.py` has no `--out` today and writes fixed paths; add the stem flag so a re-run cannot overwrite the committed report, then run it at HEAD | a new report beside `results/handover.md` reads **PASS**, recall@10 0.9167 and refusal 1.0000, and names `41e9123`-or-later as its HEAD |
| **C2** | `M49 · NFR-14 · the dashboard reads the reports that carry a decision` | `scripts/dashboard.py` gains the M21–M48 panels, `dashboard.html` is regenerated at HEAD, and a new `tests/test_dashboard.py` fails when a declared panel's source JSON is absent | the test is red before the panels land and green after; every decision-bearing report has a panel, so `docs/16` §7 clause 5 can be ticked |
| **C3** | `M49 · NFR-14 · the case for the system is one PDF and one recording` | architecture PDF from `docs/08` (`pandoc` → browser print, since no TeX engine is installed); demo recording per `docs/15` (WebM, 5-minute cap, no `ffmpeg`); `docs/08`'s `Version 1.0 · design (pre-implementation)` label corrected; `docs/15`'s "no video is committed" paragraph replaced with how the committed one was made | both files committed and open; the recording shows answer → refusal → `"mode": "blocked"` from `GET /v1/ask` → degraded → dashboard, and says why the tenant split (a request header) is cited from `results/safety.md` instead of filmed |
| **C4** | `M49 · FR-27 · phase 6 closes on the two documents a reader opens first` | README gains a runnable one-command path plus its no-`make` fallback; README-HR rewritten against the artefacts; `docs/02` §10 boxes ticked or explicitly admitted; `docs/16` §7 clause 5 ticked; release note; CI run on the phase commit | pytest / ruff / limits / corpus / gate / safety green, and a CI run on the phase commit is green |

**Why this order.** C1 comes first because the narrative quotes the handover, and quoting a number
measured on 18 November would repeat the drift M20 existed to remove. C2 comes before the prose
because README-HR links `dashboard.html` as "the whole system on one page", so the page has to be
complete before a document points at it. C3 before C4 because the README has to link the PDF and
the recording, and the recording has to show the dashboard C2 just regenerated. C4 is last because
it is the commit that makes claims, and a claim is only writable once the artefact exists.

**Done so far:** C1 at `3526d64` (the handover, PASS, written beside the M20 record), C2
(fifteen declared panels, `dashboard.html` regenerated at HEAD, `tests/test_dashboard.py`), and
C3 at `81f7c35` (`docs/architecture.pdf` from `docs/08`, `docs/demo.webm` from `docs/15`,
both documents relabelled), C4 at `79fd9a4` (README opens with four numbers and one command plus
its no-`make` form, README-HR links the PDF and the recording, `docs/02` §10 ticked or admitted,
`docs/16` §7 clause 5 re-checked, [`phase-6.md`](releases/phase-6.md) written). **Phase 6 is closed.**

**What C4 swept.** README-HR carried `tag v1.4`, `20 milestones`, `15 release tags`, `23 committed
measurement reports`, `16 gaps`, `12 design records`, `17 design documents`, `71 files / 2,628
lines`, and a performance row (`p95 9.89 ms over 15 minutes`) naming the older interactive soak.
All of them now read the tree: 49 milestones, 22 tags, 81 reports, 24 gaps, 13 decision records,
19 design documents, 59 files / 5,298 lines, and 22.52 ms over 30 minutes. The engineering README's
`Frozen evaluation question sets` reads 8 (v1–v7 plus the temporal set), and its `Automated tests`
row is 276.

One measurement in this sweep was wrong when C4 wrote it: the READMEs said 271 tests because that
was the count in the C2 note, and the collector says 276. `tests/test_citations.py` now checks every
count either README states against the repository — the test count by asking the collector, the
report count from `git ls-files results`, the ADR and design-document counts, the tag count, and the
commit count against the commit the sentence names — so a sentence that drifts fails the suite by
name.

**Not in phase 6**, and not to be smuggled into C1–C4: FR-17 (needs an answerability model), a write
API (ADR-0012 stands), `docker compose up --build` (no daemon here, L24), a multi-worker scrape,
and any change to `src/` beyond the dashboard script.

## Deliberately not done here, and what happened instead

- The clean-clone handover was **not** re-run at the start: `results/handover.md` still records an
  earlier commit. It was re-run as C1 at HEAD, written beside that record rather than over it:
  [`results/handover-m49.md`](../results/handover-m49.md), PASS.
- README, demo video and the architecture PDF were untouched at the start. C3 built the PDF and the
  recording, and C4 rewrote both READMEs against them.
- `docs/02` §10 boxes 1–8 and 12–15 were open. C4 ticked eight of them and admitted four in the
  boxes' own words: no `make` target has run here, the latency reports carry no interval, escalation
  is not filmed, and the resume pack is a template.
