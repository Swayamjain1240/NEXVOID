# NEXVOID
### Multi-Tenant RAG & Retrieval Intelligence Engine

**Evidence-driven answers. Measurable retrieval. Safety by design.**

NEXVOID is a small, multi-tenant Retrieval-Augmented Generation (RAG) service in Python. It finds
the right passage with BM25 and dense search, fuses the two ranked lists with Reciprocal Rank
Fusion, and answers with an extractive sentence that carries its citation. If the corpus does not
support an answer, it refuses and says why.

The whole service runs on the Python standard library and NumPy. SQLite holds the documents. There
is no container, no vector database and no model server.

A non-engineering summary for reviewers is in [`README-HR.md`](README-HR.md).

---

## Status

**Complete.** All six phases are built, and every requirement in the ledger has a test and a
receipt. The last QA pass re-ran the unit suite, the live API contract, auth, degraded mode, the
negative probes, a 30-minute soak, the load curve and the clean-clone handover, and closed three
defects it found ([`docs/20-qa-findings.md`](docs/20-qa-findings.md)).

Not measured, and stated as such: line coverage, a Docker build, and a visual pass on the dashboard
and demo page. The open limitations are in [`docs/17-limitations.md`](docs/17-limitations.md), each
with the path it would take to close.

---

## At a glance

| question | answer | the receipt |
|---|---|---|
| Does it find the right passage? | recall@10 **0.9167** hybrid, **0.9583** best configuration, 24 frozen questions | [`results/ablation.md`](results/ablation.md) |
| Is it fast enough? | p95 **18.19 ms** at 10 users (burst), **22.52 ms** over a 30-minute soak, 0 failed requests | [`results/bench.md`](results/bench.md), [`results/soak-m46.md`](results/soak-m46.md) |
| Does it hold up under sustained load? | 1.66M requests, p95 **24.02 ms** on the QA re-run, 0 shed, memory flat | [`results/soak-qa-default.md`](results/soak-qa-default.md) |
| Can it be abused? | **40/40** prompt injections refused, **0** cross-tenant leaks across 12 probes | [`results/safety-m47.md`](results/safety-m47.md) |
| Do the numbers hold on a fresh clone? | clean clone, same commands, same numbers: **PASS** | [`results/qa-handover.md`](results/qa-handover.md) |

## Quick start

One command, from a clean clone:

```bash
make setup && make ingest && make eval && make serve   # then open http://127.0.0.1:8070/
```

No `make` on the machine? The targets are one-line wrappers. The same four steps as plain commands,
which is what the machine behind every number in `results/` runs
([`docs/19-phase6-setup.md`](docs/19-phase6-setup.md)):

```bash
python -m venv .venv && ./.venv/Scripts/python.exe -m pip install -e .   # .venv/bin/python on Unix
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db ingest corpus/campus
./.venv/Scripts/python.exe -m eval.run_eval
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db serve
```

Ask a question against the revision that was in force on a date:

```bash
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db ask "minimum attendance in each course" --as-of 2024-06-01
```

**For a demo, set the trained encoder**: `ATLAS_EMBEDDER=potion-base-8M`. The default hashed
stand-in false-accepts off-topic questions that the trained one refuses
([`docs/13-handover-runbook.md`](docs/13-handover-runbook.md), §0). The five-behaviour walk-through
is [`docs/15-demo-script.md`](docs/15-demo-script.md); [`docs/demo.webm`](docs/demo.webm) is the
recording of it.

---

## The life of one request

```text
GET /v1/ask?q=...  →  parse  →  auth + tenant scope  →  validate  →  guard (blocked?)
                  →  retrieve (BM25 | dense → RRF → rerank)  →  confidence gate
                  →  extract one sentence  →  answer + citation   (or refuse with a reason)
```

Each step is a module, and each refusal has a named reason: `blocked` (injection guard),
`low_confidence` (score under theta), `unknown_terms` (the content words are not in the corpus).
The response carries the path it took, per-stage timings, and the terms that were not found — so
"why was I refused?" is answerable without a debugger. The full trace is
[`docs/14-request-trace.md`](docs/14-request-trace.md).

## API

| endpoint | what it does |
|---|---|
| `GET /v1/ask?q=...&as_of=YYYY-MM-DD` | retrieve, gate, extract; returns text, citations, confidence, diagnostics |
| `POST /v1/ask` | same, with a JSON body |
| `GET /v1/metrics` | counters per route, cache hit rate, admission block, reload health |
| `GET /v1/healthz` (also `/health`) | liveness; never shed |
| `GET /` | the served demo page |

Errors are JSON with a code: `400 INPUT_INVALID`, `401 AUTH_REQUIRED`, `403 TENANT_FORBIDDEN`,
`405 METHOD_NOT_ALLOWED`, `503 OVERLOADED` with `Retry-After`. The contract is checked by
`python -m eval.api_contract` ([`results/api_contract.md`](results/api_contract.md)).

**Tenancy.** A request names its tenant with `X-Tenant`. With `ATLAS_API_TOKENS="tok-a=campus,tok-b=hostel"`
the token *names* the tenant, so another tenant's header is a **403**, not a filtered result. Every
read passes the tenant into the store, so a scoped read is a parameter and never a filter applied
afterwards. An unknown tenant is a refusal, never a fallback. Probe results:
[`results/tenancy.md`](results/tenancy.md).

---

## What it does

**1. Hybrid retrieval.** BM25 (keywords) and dense vectors (meaning) each return 50 candidates;
RRF fuses them by rank; a small reranker reorders the pool. Ablation shows which stage helps and
which does not (5 configurations × 2 encoders): [`results/ablation.md`](results/ablation.md).

**2. Answers with a citation, or no answer.** The answer is one sentence lifted from the winning
passage, so grounding is true by construction — nothing is generated. A confidence gate and a
corpus-vocabulary check decide between answering and refusing.

**3. Temporal revisions.** Every document keeps each revision with `valid_from` / `valid_to`. The
date filter runs inside both retrievers, before fusion, so a superseded revision cannot influence a
ranking. A rule that did not exist yet is refused, and the refusal names the date it takes effect.
Version accuracy **1.0000**; undated control leaks into the future 4 times out of 9:
[`results/temporal.md`](results/temporal.md).

**4. Tenant isolation.** Tested, not assumed: 0 leaks across 12 probes.

**5. Safety.** A guard runs before the index is touched, refused queries never reach retrieval, and
logs are audited for raw values (133 lines, 0 values): [`results/safety-m47.md`](results/safety-m47.md).

**6. Operation.** Admission control answers `503 OVERLOADED` instead of queueing, an exact answer
cache keys on `(tenant, query, mode, as_of, corpus_hash)`, ingests append without a rebuild, and
`/v1/metrics` plus a Prometheus endpoint publish all of it.

---

## Evidence

Every number below comes from a committed report in `results/`. Regenerate any of them with the
`make` target named in the report's own header.

| area | result | report |
|---|---|---|
| Retrieval | recall@10 0.9167 hybrid, 0.9583 best config, 95% Wilson intervals | [`ablation.md`](results/ablation.md) |
| Burst latency | p95 18.19 ms at 10 users, 0 failures | [`bench.md`](results/bench.md) |
| 30-minute soak | p95 22.52 ms, 1.66M requests, 0 shed (re-run: 24.02 ms, 861 rps) | [`soak-m46.md`](results/soak-m46.md), [`soak-qa-default.md`](results/soak-qa-default.md) |
| Admission control | 4 slots, 50 users → 84% shed, served p95 79.05 ms, healthz still 200 | [`overload.md`](results/overload.md) |
| Worker processes | p95 24.96 → **5.10 ms** from 1 to 4 workers | [`workers.md`](results/workers.md) |
| Exact cache | **90.0%** hit on a repeat-heavy mix, hits answered in 1.64 ms | [`cache.md`](results/cache.md) |
| Retrieval path | 2.21× faster (0.755 → 0.342 ms) with identical answers | [`perf-m22.md`](results/perf-m22.md) |
| Growth at scale | append 575 ms vs 11,311 ms rebuild (19.7×) at 10k chunks | [`scale.md`](results/scale.md) |
| Writes at scale | revise 344 ms (36.2×), delete 215 ms (58×), re-ingest 242 ms (78.8×) | [`scale-m39.md`](results/scale-m39.md), [`scale-m43.md`](results/scale-m43.md) |
| Compaction | 2,010 dead rows (8.23 MB) → 0 tombstones in 11,099 ms | [`compact.md`](results/compact.md) |
| Live ingest | three arms, nine rotated rounds, split reported as dropped | [`soak-interleaved-cow.md`](results/soak-interleaved-cow.md) |
| Determinism | 0 differences between identical runs | [`determinism.md`](results/determinism.md) |
| Handover | fresh clone, same commands, same recall, refusal and latency | [`qa-handover.md`](results/qa-handover.md) |

The index of all reports is [`results/EVIDENCE.md`](results/EVIDENCE.md).

---

## Configuration

| variable | default | meaning |
|---|---:|---|
| `ATLAS_EMBEDDER` | `hashed-tfidf-d1024` | `potion-base-8M` selects the trained encoder |
| `ATLAS_API_TOKEN` | empty | shared bearer token; spans every tenant |
| `ATLAS_API_TOKENS` | empty | `tok=campus,tok2=hostel`; the token names its tenant |
| `ATLAS_MAX_INFLIGHT` | 32 | requests served at once |
| `ATLAS_MAX_WAITING` | 64 | requests allowed to wait for a slot |
| `ATLAS_ADMISSION_WAIT_MS` | 25 | how long a waiter waits before the 503 |
| `ATLAS_CACHE_SIZE` | 256 | exact-answer cache entries per process; 0 disables |
| `ATLAS_RELOAD_MS` | 1000 | how often a process checks the store for an ingest; 0 disables |
| `ATLAS_SHARED_REFRESH` | off | `1` shares vector rows with the parent view on a grow |
| `ATLAS_FAULT` | empty | fault injection for the degraded-mode test |
| `ATLAS_PERF_NAIVE` | off | `1` restores the pre-M22 code path, for the ablation arm |

---

## Repository layout

```text
src/atlas/          the service: handler, api, admission, cache, refresher, guard, answer,
                    select, generate, metrics, exposition, fsm, config, cli
src/atlas/retrieval/ BM25, dense, RRF, reranker, confidence, incremental grow + compaction
src/atlas/store/    SQLite schema, tenant-scoped reads/writes, corpus versions
bench/              12 load, soak, scale, memory and overload harnesses (not shipped)
eval/               frozen-set evaluation, safety probes, gate, api contract, tenancy, determinism
scripts/            limits, corpus checks, dashboards, the clean-clone handover
tests/              279 tests: units, contract, architecture rules, isolation, temporal
docs/               20 design documents, 13 ADRs, runbook, demo script, limitations
results/            83 committed measurement reports, each with its provenance header
corpus/campus/      18 policy documents (frozen); corpus/temporal/ dated revisions
deploy/             Dockerfile, compose, Prometheus + Grafana config
dashboard.html      the operations dashboard the service serves
```

## Testing and CI

```bash
make test      # python -m pytest — 279 tests
make lint      # ruff, 100-character lines
make limits    # no source file over 200 lines (scripts/ exempt)
make corpus    # corpus integrity and counts
make ci        # all of the above, then the eval gate and the safety probes
```

| Engineering check | Result |
|---|---:|
| Automated tests | 279 |
| Architecture rules enforced by the import-graph test | 18 |
| Source files over the 200-line ceiling | 0 |
| Eval gate on CI | recall floor and refusal ≥ 0.9 |

CI is `.github/workflows/ci.yml` and fails at lint first. Lint, limits, corpus, tests, the eval gate
(`refusal ≥ 0.9`, recall floor) and the safety probes run on every push. The gate has a
deliberately broken arm in [`results/ci-gate-m47.md`](results/ci-gate-m47.md) as a demonstration
that it can fail.

---

## Documentation

| document | what it answers |
|---|---|
| [`docs/07-software-requirements.md`](docs/07-software-requirements.md) | the requirements every test and report traces back to |
| [`docs/08-architecture.md`](docs/08-architecture.md) | the modules, their rules, and the import graph the test enforces |
| [`docs/14-request-trace.md`](docs/14-request-trace.md) | one request, stage by stage, with timings |
| [`docs/13-handover-runbook.md`](docs/13-handover-runbook.md) | run, operate, back up, restore |
| [`docs/17-limitations.md`](docs/17-limitations.md) | 24 named limitations and what would close each |
| [`docs/20-qa-findings.md`](docs/20-qa-findings.md) | the last QA pass: what ran, what it found, what it did not check |
| [`docs/adr/`](docs/adr) | 13 decisions, each with the alternative it rejected |
| [`docs/architecture.pdf`](docs/architecture.pdf) | the same architecture as a printable sheet |

## Limitations

The corpus is 18 documents and the golden set is 24 questions. Security results cover the
documented probes. Benchmarks are single-node on one desktop, so the host's own load moves them a
few percent. Refusal generalisation has a recorded out-of-sample failure (1.0000 → 0.1667) that is
kept in the history rather than tuned away. Temporal history is shallow: six authored revisions, no
transaction-time axis. [`docs/17-limitations.md`](docs/17-limitations.md) is the full list.

## Author

**Swayam Jain** — B.Tech Computer Science Engineering | AI Engineering | Backend Systems | RAG

- GitHub: [Swayamjain1240](https://github.com/Swayamjain1240)

---

**NEXVOID — engineering retrieval systems where every answer has evidence and every metric has a methodology.**
