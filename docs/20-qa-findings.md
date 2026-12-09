# 20 — Full QA pass: what ran, what broke, what is still unchecked

This is the record of a full quality-assurance pass, run on 2026-12-09 against `f031978` plus the
fixes named in §4. It covers unit, functional, negative-path, security-adjacent and non-functional
testing. Every number below was read from a run on this machine, and the harness runs that rewrite a
committed report were restored from git afterwards, so the committed evidence in
[`results/`](../results/) still belongs to the commit each report names.

## 1. What ran

| layer | command | result |
|---|---|---|
| unit + integration | `pytest` | **279 passed** in ~75 s |
| HTTP contract, live server | `python -m eval.api_contract` | **PASS**, 15/15 probes (happy and failure paths) |
| token-to-tenant isolation | `python -m eval.tenancy` | **PASS**, 403 on the other tenant, 200 on the named one |
| noisy input | `python -m eval.robustness` | ran; misspellings still cost recall, as L-series says |
| determinism | `python -m eval.determinism` | **PASS**, two runs, 0 differences |
| injection suite | `python -m eval.safety --out qa-safety` | 40/40 blocked, 0 tenant leaks, 0 PII leaks, 3 degraded answers |
| evaluation gate | `python -m eval.run_eval --gate` | **gate ok**, recall@10 0.9167, refusal 1.0000 |
| CLI round trip | `atlas ingest / stats / ask / backup / restore` | 18 docs, 34 chunks; re-ingest 0 new; restore reproduces 18/34 |
| auth, live server | 2-token map, 7 probes | 401 without token, 401 wrong token, 403 other tenant, 200 own tenant |
| degraded mode | `ATLAS_FAULT=generator`, 4 probes | answer served, `degraded: true`, citation kept |
| negative paths | 31-probe script | 31 pass, 0 fail, 5 informational (see §3) |
| load, 1/5/10/50 users | `python -m bench.load_test` | p95 **2.05 / 4.93 / 5.49 / 9.49 ms**, 0 failures |
| short soak, 8 rounds × 2,500 | `python -m bench.load_test` | p95 **10.94–14.46 ms**, p99 ≤ 19.75 ms |
| overload shedding | `python -m bench.overload` | 2,000 offered, 493 served, **1,507 shed (75.3%)**, served p95 89.13 ms |
| memory under load | RSS samples around 3,640 requests | steady at **109 MB**, no growth |

## 2. Resource and shape checks

`GET /v1/ask` returns the eleven documented fields plus four stage timings; `POST /v1/ask` returns
the same `text` as `GET`; a malformed body, a JSON array, a missing `query`, a blank `q` and an
unknown field are all **400** with `{"error": {"code", "message"}}` and no traceback; unknown routes
are **404**; offered-but-unsupported methods are **405**. `/v1/metrics` counts the probe's own
requests; `/metrics` serves Prometheus text; `/` serves `web/demo.html`. 80 concurrent requests from
8 threads all returned 200.

## 3. Observations that are not defects

- **Liveness says `ok` during a fault injection.** `/v1/healthz` reports liveness, not readiness, and
  `status` is a constant; the degraded fact is on each answer (`degraded: true`). No document claims
  otherwise, so this is recorded, not changed. A readiness route would be new scope.
- **A 6,000-character query is answered, not rejected.** There is no documented length ceiling, so
  the probe records the 200 and does not judge it. A ceiling is a product decision.
- **`atlas ask` exits 0 on a refusal.** A refusal is a correct answer to the product's question, so
  the exit code is success; the refusal line names the reason and θ.
- **16 of 2,500 requests failed in the first round started 6 s after a restart.** Three controlled
  cold rounds afterwards returned 2,500/2,500 with zero failures, and the server log showed no 5xx,
  so this is recorded as startup contention and not reproduced.

## 4. Defects found and fixed in this pass

| # | defect | fix |
|---|---|---|
| F1 | `HEAD` (and `OPTIONS`, `TRACE`) fell through to `BaseHTTPRequestHandler` and answered **501 with an empty body**, while `server.py` publishes 405 for an unsupported method (FR-23) | `handler.py` binds them to the 405 path; test `test_methods_the_api_does_not_offer_are_405_not_501` |
| F2 | `bench/overload.py` wrapped `atlas.handler.answer_query`, a name the M25 cache refactor removed: the harness died with `AttributeError` before sending a request, so the committed overload report could not be reproduced | wraps `answer_with_cache`; test `test_the_overload_harness_pads_the_served_call` |
| F3 | `bench/load_test.py` raised `TypeError` when every request failed (p95 `None`), instead of writing a failed report | report writes `no data` and **FAIL**; test `test_a_dead_server_writes_a_failed_report_not_a_traceback` |

F2 and F3 are harness defects, not product defects, but both would have let a report outlive the code
it describes — which is what this pass exists to prevent.

## 5. Not checked here

- The **30-minute soak** was re-run at HEAD as
  [`results/soak-qa-default.md`](../results/soak-qa-default.md): 1,549,163 requests, 0 failures, 0 shed,
  p50 9.67 ms, p95 **24.02 ms**, p99 34.43 ms, 861 rps, RSS 38.0 -> 25.5 MB (max 42.8). The
  committed [`results/soak-m46.md`](../results/soak-m46.md) reads p95 22.52 ms at 921 rps, so the
  two agree within 1.50 ms (6.7%) on a different day and a different host load (L13). The first
  attempt at this run set `ATLAS_EMBEDDER=potion-base-8M` and read p95 43.38 ms at 505 rps; that
  encoder is not the one behind the committed reading, so the run was discarded and not committed.
  The soak report's provenance block does not record which encoder served the run, so a reader
  cannot tell the two apart from the receipt alone: recorded here, not changed.
- The **clean-clone handover** was re-run at HEAD as [`results/qa-handover.md`](../results/qa-handover.md):
  **PASS**, recall@10 **0.9167** (expected 0.9167) and refusal accuracy **1.0000** (expected 1.0000)
  from a `git archive HEAD` clone with a brand-new virtualenv, so the gap this pass found is closed.
- **Line coverage** was not measured: no coverage tool is installed in this environment.
- **Docker** was not built: there is no Docker daemon on this machine (L24, unchanged).
- The **dashboard and demo page** were fetched and checked for their hooks, and the page rendered
  HTML, but no human or automated visual pass was made in this run.
