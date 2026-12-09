# NEXVOID
### Multi-Tenant RAG & Retrieval Intelligence Engine

**Evidence-driven answers. Measurable retrieval. Safety by design.**

NEXVOID is a lightweight, multi-tenant Retrieval-Augmented Generation (RAG) service built in Python. It combines BM25 sparse retrieval, dense vector embeddings, and Reciprocal Rank Fusion (RRF) to retrieve relevant evidence and generate extractive, citation-backed answers.

Designed around minimal dependencies, tenant isolation, measurable performance, and reproducible evaluation, NEXVOID explores how reliable RAG systems can be engineered without unnecessary infrastructure complexity.

A non-engineering summary for reviewers and hiring managers is in [`README-HR.md`](README-HR.md).

---

## Status

**Complete.** All six phases are built, and every requirement in the ledger has a test and a
receipt. The last QA pass re-ran the unit suite, the live API contract, auth, degraded mode, the
negative probes, a 30-minute soak, the load curve and the clean-clone handover, and closed three
defects it found (`docs/20-qa-findings.md`). Not measured here, and stated as such: line coverage,
a Docker build, and a visual pass on the dashboard and demo page. The open limitations are listed
in `docs/17-limitations.md` with the path each one would take to close.

---

## At a glance

| question | answer | the report |
|---|---|---|
| Does it find the right passage? | recall@10 **0.9167** hybrid, **0.9583** for the best configuration, 24 frozen questions | [`results/ablation.md`](results/ablation.md) |
| Is it fast enough to use? | p95 **18.19 ms** at 10 users (burst), **22.52 ms** over a 30-minute soak, 0 failed requests | [`results/bench.md`](results/bench.md), [`results/soak-m46.md`](results/soak-m46.md) |
| Can it be abused? | **40/40** prompt injections refused, **0** cross-tenant leaks across 12 probes | [`results/safety-m47.md`](results/safety-m47.md) |
| Do the numbers hold on a fresh clone? | clean clone, same commands, same numbers: **PASS** | [`results/handover-m49.md`](results/handover-m49.md) |

One command, from a clean clone:

```bash
make setup && make ingest && make eval && make serve   # then open http://127.0.0.1:8070/
```

No `make` on the machine? The targets are one-line wrappers; `Running the Project` below has the
same four steps as plain `python` commands.

## Overview

Traditional RAG implementations often focus on generating answers while overlooking retrieval quality, tenant isolation, refusal reliability, and operational performance.

NEXVOID approaches these challenges as an engineering problem.

The system focuses on:

- Hybrid information retrieval.
- Evidence-backed answer generation.
- Multi-tenant data isolation.
- Prompt-injection refusal controls.
- Low-latency request processing.
- Reproducible evaluation and benchmarking.
- Modular architecture with enforced design constraints.

## Architecture

```text
                 User Request
                      |
                      v
              Request Validation
                      |
                      v
               Safety / Refusal Gate
                      |
                      v
              Tenant Identification
                      |
                      v
             Hybrid Retrieval Engine
                /           \
               v             v
          BM25 Search    Dense Search
               \             /
                \           /
                 v         v
              Reciprocal Rank
                 Fusion (RRF)
                      |
                      v
              Evidence Selection
                      |
                      v
             Extractive Answering
                      |
                      v
              Citation Generation
                      |
                      v
                Final Response
```

**Infrastructure**

- Python standard library HTTP server
- SQLite for persistent storage
- NumPy for numerical operations
- Lightweight, single-node deployment architecture

## Core Engineering Features

### 1. Hybrid Retrieval Engine

Combines complementary retrieval techniques to improve evidence discovery.

- **BM25:** Lexical retrieval for keyword-based matching.
- **Dense Retrieval:** Semantic similarity using vector embeddings.
- **Reciprocal Rank Fusion:** Combines rankings from sparse and dense retrieval.
- **Reranking:** Evaluated through controlled ablation experiments to identify retrieval bottlenecks.

### 2. Citation-Backed Answer Generation

- Retrieves evidence from the indexed document corpus.
- Produces extractive answers grounded in retrieved content.
- Associates answers with supporting citations.
- Avoids presenting unsupported information as retrieved evidence.

### 3. Multi-Tenant Isolation

- Separates retrieval contexts across tenants.
- Applies tenant-aware request handling.
- Evaluates cross-tenant isolation using dedicated security probes.

### 4. Safety-First Refusal Controls

- Implements a dedicated refusal gate.
- Evaluates prompt-injection handling against a frozen test set.
- Records trace identifiers for request-level investigation.
- Captures four per-stage timing measurements.
- Audits application logs for exposure of raw personal values.

### 5. Lightweight Architecture

- Uses Python standard-library HTTP infrastructure.
- Uses SQLite for persistence.
- Uses NumPy as the only runtime dependency.
- Enforces a 200-line ceiling for individual modules.
- Enforces 18 architecture rules through an import-graph test.

### 6. Temporal Revision Windows

- Keeps every revision of a document with the date range it was in force (`valid_from`, `valid_to`).
- Filters by date inside both retrievers, before fusion, so a superseded revision cannot influence a ranked result.
- Answers a question as of a date, and refuses a rule that did not exist yet while naming the date it took effect.

---

## Benchmark Results

The following results come from the project's recorded evaluation reports and apply to their stated datasets and operating conditions.

### Retrieval Quality

| Metric | Result |
|---|---:|
| Evaluation corpus | 18 documents |
| Frozen golden queries | 24 |
| Hybrid Recall@10 | 0.9167 |
| Best reranked configuration, Recall@10 | 0.9583 |
| Confidence intervals | 95% Wilson intervals |
| Ablation configurations | 5 configurations × 2 encoders |

The ablation study evaluated retrieval configurations to isolate the reranking stage as a performance bottleneck.

### Latency and Throughput

| Benchmark condition | Result |
|---|---:|
| Burst workload | 10 concurrent users |
| Burst p95 latency | 18.2 ms |
| Sustained workload | 30 minutes |
| Sustained p95 latency | 22.52 ms |
| Failed requests | 0 |

These measurements describe the tested single-node workloads, not a guarantee of performance under arbitrary production traffic.

Under a live ingest the same tail is bracketed rather than guessed at: [`results/soak-interleaved-cow.md`](results/soak-interleaved-cow.md) runs three arms on the shipped index — a control that writes into a tenant nobody reads, a writer appending into the served tenant, and a pre-grown 48-document view held still — **three times each, ten minutes each, in a rotated order**. Medians are 22.47 / 24.14 / 30.33 ms p95, in the order the model predicts but with overlapping ranges, so writing beside the service is not separable from the host's own movement and the split is reported as dropped rather than restated; throughput orders the same way in all three rounds (909.3 / 844.6 / 680.0 rps). [`results/soak-interleaved.md`](results/soak-interleaved.md) is the same nine-arm rotation on the pre-copy index, kept for comparison. The check that watches for an ingest runs on one background thread per tenant, so no request pays for it.

### Security Evaluation

| Security test | Result |
|---|---:|
| Prompt-injection refusal probes | 40/40 |
| Cross-tenant leakage probes | 0 leaks across 12 tenants |
| Audited log lines | 133 |
| Raw personal values observed in audited logs | 0 |

These are observed results from the tested security cases, not proof of universal prompt-injection resistance or complete privacy compliance.

### Testing and Reproducibility

| Engineering check | Result |
|---|---:|
| Automated tests | 279 |
| Architecture rules enforced | 18 |
| Architecture decision records | 13 |
| Frozen evaluation question sets | 8 (v1–v7 + temporal) |
| Determinism probe | 0 differences |
| Dated temporal questions | 12 |

The project also includes a CI quality-gate failure demonstration and a clean-clone handover procedure.

### Temporal Correctness

| Temporal check | Result |
|---|---:|
| Dated evaluation questions | 12 |
| Version accuracy (top passage is the revision in force) | 1.0000 |
| Not-yet-in-effect refusals that name the effective date | 3 / 3 |
| Citations post-dating the question (future leaks) | 0 |
| Control: undated runs citing a not-yet-effective revision | 4 of 9 |

Six dated revisions of three policies make "what did this rule say in 2024" answerable. Without the date filter, four of nine dated questions are answered from a revision that did not exist yet, and every not-yet question is answered instead of refused. Full table: `results/temporal.md`.

### Retrieval Path Optimisation (M22)

| Retrieval path | mean | p95 | qps | `fold_plural` calls/query |
|---|---:|---:|---:|---:|
| before (`v1.5.0`) | 0.755 ms | 1.469 ms | 1,324 | 564 |
| after (`v1.6.0`) | 0.342 ms | 0.797 ms | 2,924 | 138 |

Both arms run in one process over the same corpus, alternating across three repeats (median reported), and the script fails unless they return identical text, citations, confidence and refusal decisions — so the **2.21×** cannot come from doing less work. Two changes account for it: the confidence gate reads the token sets the index already caches instead of re-tokenising the winning passage on every request, and the query is embedded once rather than twice. Full report: `results/perf-m22.md`.

### Saturation and Admission Control (M23)

| 10 unpaced users, 30 minutes | before (`v1.6.0`) | after (`v1.7.0`) |
|---|---:|---:|
| p95 | 58.40 ms | **22.88 ms** |
| p50 | 24.59 ms | 9.01 ms |
| sustained throughput | 349 rps | 910 rps |
| requests answered | 628,983 | 1,638,403 |
| failed requests | 0 | 0 |
| shed as `503 OVERLOADED` | — | 0 |

The 50 ms target now holds for 30 minutes of unpaced load, not just for a burst. The cause is worth stating precisely: the retrieval work above halved service time, and the bound shipped beside it is a **ceiling**, not the source of the gain — at ~2 ms per request ten clients keep roughly one request in flight, far below the limit of 32. When the load does exceed it, the server answers `503 OVERLOADED` with `Retry-After` instead of queueing, `/v1/metrics` publishes the capacity block, and liveness is never shed. Full report: `results/soak.md`.

To see the bound actually bind, `results/overload.md` runs it deliberately under-provisioned: **4 slots, 40 ms of padding per answer, 50 users → 84.0% shed**, served p95 79.05 ms, shed p95 37.02 ms, and `/v1/healthz` still answering 200 (15.9 ms) while every answer is refused. The padding is applied by the harness around the answer function, so the shipped server has no latency knob and the refused path never pays it.

| variable | default | meaning |
|---|---:|---|
| `ATLAS_MAX_INFLIGHT` | 32 | requests served at once |
| `ATLAS_MAX_WAITING` | 64 | requests allowed to wait for a slot |
| `ATLAS_ADMISSION_WAIT_MS` | 25 | how long a waiter waits before the 503 |
| `ATLAS_CACHE_SIZE` | 256 | exact-answer cache entries per process; 0 disables it |
| `ATLAS_RELOAD_MS` | 1000 | how often a serving process checks the store for an ingest; 0 disables |

### Worker Processes (M24)

`atlas.cli serve --workers N` puts N processes behind one listening socket, which is the portable form of `SO_REUSEPORT` (Windows does not have that option). Same 10 users, 100 requests each, one port:

| workers | p50 | p95 | rps | pids observed |
|---|---:|---:|---:|---:|
| 1 | 10.59 ms | 24.96 ms | 378 | 1 |
| 2 | 5.18 ms | 11.08 ms | 437 | 2 |
| 4 | 2.50 ms | **5.10 ms** | 587 | 4 |

p95 falls 4.9× and throughput rises 1.55×: at a fixed ten users offering one request at a time, the client caps total throughput long before the workers do, so what the extra processes buy is less queueing. Full report: `results/workers.md`.

### Exact Answer Cache (M25)

An identical question, tenant, mode, date and corpus is answered without retrieval. The key is `(tenant, query, mode, as_of, corpus_hash)`: the tenant is part of the lookup before any comparison, so a hit cannot cross tenants; the date is in it, so a 2024 question never receives the 2026 rule; and the corpus fingerprint is in it, so re-ingesting a document turns old entries into misses.

| state | requests | p50 |
|---|---:|---:|
| hit | 240 | **1.64 ms** |
| miss, cache off (control) | 264 | 2.39 ms |
| miss, cold (view warm) | 24 | 2.57 ms |

On a repeat-heavy mix (240 requests over 24 frozen questions, Zipf-weighted and invented — there is no traffic log here) **90.0%** of requests hit. The probes matter more than the 1.5×: two tenants asking the same string were answered 75 percent and 40 percent from their own documents, the same question at three dates returned three distinct revisions, and a re-ingested document was a miss carrying the new figure. Full report: `results/cache.md`.

### Growing Without Rebuilding (M26)

An ingest no longer drops the tenant view. New chunks are appended — BM25 postings, vector rows, token caches, ranker features — and every vector already computed is reused; SQLite runs in WAL mode so an ingest can run while the process serves, and `ATLAS_RELOAD_MS` is how often a serving process checks for one.

| chunks | cold start | warm query p50 | rebuild | append 5 documents |
|---|---:|---:|---:|---:|
| 34 | 47.8 ms | 0.17 ms | 60.0 ms | 27.1 ms |
| 1,053 | 1,179 ms | 2.40 ms | 1,307 ms | 84.0 ms |
| 10,053 | 12,937 ms | 35.14 ms | 11,311 ms | 575 ms |

At 10k chunks an append costs **575 ms against the 11,311 ms rebuild measured beside it in the same run (19.7×)**, and a warm query 35.14 ms — close to linear in the corpus, which is the arithmetic an ANN index would have to beat and does not at these NFRs. Read the ratio, not the milliseconds: this session ran 20–30% slower than the `v1.10.0` one (cold start 12.9 s against 10.9 s), and the growth that writes a new view instead of extending the old one costs about +27% on the append (453 → 575 ms against a rebuild that landed within 1%), which is still one order of magnitude below the rebuild it avoids. Cold start is the expensive number and is paid once per process. The 1k and 10k levels are generated text: a cost measurement, not a quality claim. Full report: `results/scale.md`.

A write that is not an append no longer rebuilds either (M39). A **revised document** — a new effective date closing the open revision — costs **344 ms** at 10,053 chunks against the **12,452 ms** rebuild measured beside it in the same run (36.2×), and a **deletion** costs **215 ms** (58.0×): the old chunks keep their text, their slots and their postings, so only the index's live set and BM25's idf move, and idf is O(vocabulary) rather than O(corpus). A re-ingest at an unchanged effective date no longer rebuilds either (M43): it costs **242 ms** at 10,053 chunks against the **19,103 ms** rebuild beside it in that session (78.8×), by tombstoning the old rows and appending the new text, so no posting list and no vector row is rewritten (`results/scale-m43.md`). What remains of L21 is that every patched write leaves the old rows on the idf they were built with, and a tombstone or a re-ingest holds its replaced rows until the next rebuild, which is compaction (M45): at 10,053 chunks a 10% deletion and a 10% re-ingest left **2,010 dead vector rows (8.23 MB) of the 11,058 held**, and `make compact` (`HybridIndex.compact`) rebuilt the 9,048 live rows in **11,099 ms** with **0 tombstones left** (0.74 MB/s) — the cold start's cost, performed for one tenant, never on a request path and scheduled by nothing. Only the vector rows are weighed: the token sets, posting lists and document lengths are held too, but they sit under 0.1 MB beside the matrix (`results/compact.md`). Both patched writes also hold under load (M41): a writer changing the corpus every 5 s for two minutes at 10 unpaced users made 24 dated revisions with 0 failures and p95 28.16 ms, and 24 deletions of a pre-ingested pool with 0 failures and p95 30.46 ms, and the reload thread took 23 `revise` and 23 `prune` outcomes with no rebuild. That is one arm — the append soak is another session, so the two are compared as readings, not as a paired difference. Full reports: `results/soak-revise.md`, `results/soak-delete.md`.

The copy's memory is measured beside its time. Holding two views while a grow is in flight costs **39.5 MB at 10k chunks** — the vector matrix itself, **8% of the process**, held for the grow's 510 ms median and released inside the same round — and the resident set moved 494.2 -> 520.8 MB over ten rounds and 150 new chunks, so nothing accumulates per grow. Full report: `results/memory.md`.

That copy is optional and priced (M40). `refresh(shared=True)` keeps the vector rows as blocks shared with the view the grow came from, so at 10,050 chunks a grow holds **0.0 MB against 39.5 MB** over ten grows — the 39.3 MB matrix — and the grow costs 332.2 ms against 344.5 ms; a shared view is then scored in eleven dots instead of one matrix product. Its cost on the request path is only **bounded**, not measured: p95 reads 42.28 ms after a shared grow against 42.36 ms after a copied one, a -0.73 ms difference inside a 0.84 ms floor, the 95% interval on ten paired differences. It stays off by default, because every committed latency report belongs to the code that takes the copy. The first report read p95 on sequential 200-query blocks and could not resolve the tail; the interleaved re-measurement is in `results/copy-rows-paired.md`. Under a live server (M42) the two arms cannot share one process, so `ATLAS_SHARED_REFRESH` is read at boot and two rounds swap it between two servers; the crossover puts the grow's cost at **-0.05 ms inside a 0.05 ms floor**, pooled over ~58,000 paired requests per round with 0 failures (`results/load-rows.md`). Full reports: `results/copy-rows.md`, `results/copy-rows-paired.md`, `results/load-rows.md`.

---

## Evaluation Methodology

NEXVOID uses a structured evaluation process rather than relying on a single benchmark score.

### Retrieval Evaluation

- Uses frozen question sets.
- Measures Recall@10.
- Compares multiple retrieval configurations and encoders.
- Uses confidence intervals to communicate uncertainty.
- Uses ablation experiments to identify individual component contributions.

### Refusal Evaluation

- Uses dedicated prompt-injection test cases.
- Evaluates generalization across separate frozen evaluation sets.
- Tracks refusal behavior instead of assuming that a successful baseline guarantees robust protection.

### Performance Evaluation

- Measures p95 latency under burst and sustained workloads.
- Separates workload conditions when reporting latency.
- Records per-stage timings for request-level analysis.

### Reproducibility

- Maintains append-only evaluation records.
- Separates model fitting from evaluation decisions.
- Uses frozen evaluation sets to reduce accidental tuning against test data.
- Documents architectural decisions and rejected alternatives.

**Evaluation transparency:** One out-of-sample refusal evaluation exposed a substantial generalization failure, with the refusal gate score dropping from 1.0000 to 0.1667. A second signal partially recovered performance. This limitation is retained in the evaluation history rather than silently tuned away.

---

## Technology Stack

| Category | Technology |
|---|---|
| Language | Python |
| Numerical Computing | NumPy |
| Storage | SQLite |
| HTTP Infrastructure | Python Standard Library |
| Retrieval | BM25, Dense Embeddings |
| Ranking | Reciprocal Rank Fusion (RRF) |
| Evaluation | Frozen Golden Sets, Ablation Testing |
| Quality Assurance | Automated Tests, Import-Graph Checks |
| Architecture | Modular, Single-Node Design |

## Project Structure

The implementation is organized into small, independently testable modules.

```text
NEXVOID/
├── [application modules]
├── [retrieval components]
├── [evaluation reports]
├── [test suite]
├── [architecture decisions]
└── README.md
```

Refer to the repository for the current implementation and exact directory structure.

## Running the Project

Clone the repository:

```bash
git clone https://github.com/Swayamjain1240/NEXVOID.git
cd NEXVOID
```

Create and activate a virtual environment:

```bash
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install the project and its one runtime dependency:

```bash
pip install -e .
```

Then the four steps through `make` (which builds the venv itself):

```bash
make setup && make ingest && make eval && make serve
```

or directly, in the venv above — which is what the machine that produced every number in
`results/` does, because it has no `make` (`docs/19-phase6-setup.md`):

```bash
./.venv/Scripts/python.exe -m pip install -e .          # .venv/bin/python on Unix
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db ingest corpus/campus
./.venv/Scripts/python.exe -m eval.run_eval
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db serve
```

`make test` is `python -m pytest`, and `make ci` is the six steps in `.github/workflows/ci.yml`:

```bash
python -m ruff check . && python scripts/check_limits.py && python scripts/check_corpus.py \
  && python -m pytest && python -m eval.run_eval --gate && python -m eval.safety
```

The served page answers with citations or refuses; `docs/15-demo-script.md` is the five-behaviour
walk-through and [`docs/demo.webm`](docs/demo.webm) is the recording of it. The default hashed
encoder false-accepts off-topic questions that the trained one refuses, so demo with
`ATLAS_EMBEDDER=potion-base-8M` (`docs/13`, §0).

Ask a question against the revision that was in force on a given date:

```bash
./.venv/Scripts/python.exe -m atlas.cli --db data/atlas.db ask "minimum attendance in each course" --as-of 2024-06-01
```

## Engineering Principles

NEXVOID follows several engineering principles:

1. **Measure before optimizing:** Establish baselines before changing retrieval or ranking configurations.
2. **Evidence over assumptions:** Every reported benchmark must have a corresponding evaluation record.
3. **Isolation by design:** Tenant boundaries must be tested, not merely assumed.
4. **Reproducibility:** Evaluation results should be independently repeatable.
5. **Minimal dependencies:** Avoid infrastructure complexity when a simpler implementation is sufficient.
6. **Transparent limitations:** Preserve failed experiments and report generalization weaknesses.

## Current Limitations

- Retrieval benchmarks use a relatively small 18-document corpus and 24-query golden set.
- Security results are limited to the documented probe cases.
- Single-node benchmarks should not be interpreted as distributed production capacity.
- Refusal-gate generalization has demonstrated an out-of-sample weakness.
- Retrieval quality does not independently establish answer correctness for every possible user query.
- Temporal history is shallow: six authored revisions, effective dates assumed known, and no transaction-time axis.
- `as_of` answers from the revision in force on a date; it cannot reconstruct what the system said on a past date.

## Author

**Swayam Jain**

B.Tech Computer Science Engineering | AI Engineering | Backend Systems | RAG

- GitHub: [Swayamjain1240](https://github.com/Swayamjain1240)

---

**NEXVOID — Engineering retrieval systems where every answer has evidence and every metric has a methodology.**
