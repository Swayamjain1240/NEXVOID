# Phase 6 — the handover documents (M49)

**Phase:** 6 · **Milestone:** M49 · **Requirements:** FR-27, FR-28, NFR-14 ·
**Plan:** [16](../16-completion-plan.md) · **Ledger:** [19](../19-phase6-setup.md)

**Tag:** none. The last tag is `v1.11.0` (M27); phase 6 closes on the commit that adds this note, so
the tag in the README-HR footer reads `M49` rather than a version that predates twenty-two
milestones of work.

## What ships

Phase 6 adds no behaviour: retrieval, the gate, the API and the schemas are untouched, so every
number committed before it still holds. What it adds is the four things a reader opens first.

| artefact | what it is | how it was made |
|---|---|---|
| [`docs/architecture.pdf`](../architecture.pdf) | the architecture document as one file, 5 pages | `scripts/build_pdf.py`: pandoc to standalone HTML with print CSS, then headless Chrome `--print-to-pdf` (no TeX engine on this machine) |
| [`docs/demo.webm`](../demo.webm) | the five-behaviour walk-through, un-narrated | the client's tab recording, 5-minute cap, no `ffmpeg` to transcode |
| [`results/handover-m49.md`](../../results/handover-m49.md) | the clean clone re-proved at the tree being handed over | `scripts/repro_clone.py --out handover-m49`: **PASS**, recall@10 0.9167, refusal 1.0000 |
| [`dashboard.html`](../../dashboard.html) | every decision-bearing report on one page | `scripts/dashboard.py` with the fifteen M21–M48 panels declared in `scripts/dashboard_panels.py` |

The two READMEs carry the rest: `README.md` opens with four numbers and one command (plus the
same steps as plain `python` for the machine that has no `make`), and `README-HR.md` is the
two-minute version, now linking the PDF and the recording instead of describing them.

## What it cost

Three things were stated wrongly and are now corrected rather than quietly dropped.

- **The dashboard read as complete and was not.** `docs/16` §7 clause 5 claimed every
  decision-bearing report had a panel; thirteen of the seventy-eight JSON reports were read, so
  the M21–M48 reports had none. The fifteen panels now exist, and
  `tests/test_dashboard.py` fails when one is missing — the page cannot lose a panel silently again.
- **Rates printed as `1` and `0`.** The panel formatter stripped trailing zeros, so recall 1.000
  read as "1" and refusal 0.000 as "0". Decimals are now chosen by magnitude and the figures are
  tabular.
- **Two documents described artefacts that did not exist.** `docs/08` called itself a
  pre-implementation design at v1.11 (it is current, and its tag reference now matches the last
  tag), and `docs/15` said no video was committed.

## What is deliberately not claimed

The recording shows answer → refusal → injection blocked → degraded → dashboard. It does not show
the tenant split, which is an `X-Tenant` header on the JSON API that the page never sets; that
measurement is `results/safety-m47.md` (0 leaks across 12 probes) and `docs/15` says so. The video
has no narration. The PDF was checked structurally — page count, fonts, text operators — because
the PDF viewer renders blank to the screenshot path used here.

## Checks at this commit

`ruff check .` clean · `pytest -q` 271 passed · `scripts/check_limits.py` and
`scripts/check_corpus.py` clean · the eval gate and `eval.safety` pass · `dashboard.html`
regenerated at this tree · CI runs the same six steps on the push that carries this note.
