# Where the evidence for each requirement lives

`tests/test_traceability.py` reads this table and fails if a row points at a file that does not
exist, so nothing here can claim a report the repository does not have. Rows cover requirements
whose evidence is a report rather than a test that names them; the rest are cited directly in the
test or report that demonstrates them.

| id | how it is demonstrated | file |
|---|---|---|
| FR-24 | recall@k, precision@k, MRR and nDCG@10 over the frozen golden set | `results/eval_report.md` |
| FR-25 | one row per retrieval mode, compared on the same questions | `results/ablation.md` |
| FR-26 | corpus size, golden-set size, machine, timestamp and encoder in each header | `results/eval_report.md` |
| FR-27 | the eval gate fails on a recall or refusal regression; `tests/test_eval_gate.py` asserts exit 1 against an unreachable baseline on every run, and the demo records both transcripts | `results/ci-gate-m47.md` |
| FR-28 | clean clone: setup, ingest, eval, serve, in one documented sequence | `results/handover.md` |
| FR-29 | dated questions answered from the revision in force; zero citations post-date the question | `results/temporal.md` |
| FR-30 | a rule that only exists later is refused as `not_yet_in_effect` with its effective date | `results/temporal.md` |
| NFR-05 | precision@5 (capped) reported beside recall@10 | `results/ablation.md` |
| NFR-07 | 30 minutes at 10 users with zero unhandled exceptions | `results/soak.md` |
| NFR-14 | the process's own counters and per-route latency, rendered as Prometheus text and matched panel by panel against the committed dashboard | `results/observability-m48.md` |
| NFR-18 | every reported number produced offline by the hashed embedder, with no provider key | `results/eval_report.md` |
| NFR-19 | each metric in the README names the command that produced it | `README.md` |
| FR-21 | `trace_id` and four stage timings asserted on both GET and POST answers | `tests/test_api_contract.py` |
| FR-22 | `/` serves the demo page: question box, answer area, citations | `tests/test_api_contract.py` |
| NFR-08 | a failing provider returns a valid answer with `degraded=true`, never a 5xx | `tests/test_degraded.py` |
| NFR-12 | layering rules checked against the real import graph | `tests/test_architecture.py` |
| NFR-13 | every SRS id resolved to a test, report, ADR or a row in this file | `tests/test_traceability.py` |
| NFR-15 | the eval command run twice: identical payloads, 0 differences | `results/determinism.md` |
| NFR-14 | five retrieval sub-stages in every response, measured by the before/after benchmark | `results/perf-m22.md` |
| NFR-01 | the retrieval path measured with its stages split, not as one number | `results/perf-m22.md` |
| NFR-01 | 30 minutes at 10 unpaced users, p95 over served traffic plus the shed rate | `results/soak.md` |
| NFR-01 | the load curve with shed counted apart from failures, at 1/10/50 users | `results/bench.md` |
| FR-20 | `/v1/metrics` publishes the admission block: limit, queue, inflight, rejected | `results/api_contract.md` |
| NFR-01 | the bound under real concurrency: 84.0% shed at 4 slots, with served and shed p95 | `results/overload.md` |
| NFR-01 | 1/2/4 worker processes behind one port: p95 and throughput per level | `results/workers.md` |
| NFR-01 | exact cache: hit rate, latency by cache state, and the tenancy/date/invalidation probes | `results/cache.md` |
| NFR-03 | cold start, query and ingest cost at 34 / 1k / 10k chunks, rebuild shown separately | `results/scale.md`, `results/scale-m43.md`, `results/compact.md` |
