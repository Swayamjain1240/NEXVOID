# 13 — Handover Runbook (M6)

What to run, what it proves, and where every number lives. Written for the
person who inherits this repository cold.

## 0. The 60-second demo

```bash
python -m atlas.cli --db data/atlas.db ingest corpus/campus   # once
python -m atlas.cli --db data/atlas.db serve                  # then open http://127.0.0.1:8070/
```

The page answers **with citations** or refuses **below the calibrated gate**, and it draws the
line from `GET /v1/healthz` instead of a copied constant, so θ reads 0.13 with the hashed
stand-in and 0.31 with `ATLAS_EMBEDDER=potion-base-8M`. The hashed default false-accepts
off-topic questions that the trained encoder refuses, so demo the trained one. With `ATLAS_API_TOKEN` set, unauthenticated requests get
`401 AUTH_REQUIRED`; with `ATLAS_API_TOKENS="tok=campus"` the token reads only the tenant it
names, and another `X-Tenant` is `403 TENANT_FORBIDDEN`. On the make side: `make setup && make
 ingest && make serve`, and a consistent copy of the database is `make backup`, and `make restore FROM=data/backups/<copy>.db`
puts one back (it replaces `data/atlas.db`, which is why it needs `--force`).
A document is withdrawn beside it, without Python and without a rebuild:

```bash
python -m atlas.cli --db data/atlas.db delete --tenant campus --doc <doc-id>
```

M39: that is the tombstone the bench prices at **215 ms** at 10k chunks against a
**12,452 ms** rebuild, both `--tenant` and `--doc` are required, and a second run
prints `nothing deleted` and exits 0 because the store method is idempotent. Ingest stays
a CLI act (ADR-0012): there is no HTTP delete (L6; the API is read-only).
(FR-28; on Unix set `VENV_PY=.venv/bin/python`, on Windows it is
`.venv/Scripts/python.exe`).

## 1. The FR-28 clean-clone proof

The one number I could not fake, because the script runs it live every time:

```
python scripts/repro_clone.py          # receipt: results/handover.{md,json}
```

`git archive HEAD` → brand-new venv → `pip install -e .` → ingest → eval gate →
serve smoke test, then the clone's own `eval_report.json` is compared to the
committed `results/baseline.json`. Latest receipt: **recall@10 0.9167 vs
0.9167, refusal accuracy 1.0000 vs 1.0000 — PASS**. If someone claims the
repository is not reproducible, this receipt is the answer.

## 2. Evidence index (every number points at a committed file)

| Claim | Receipt |
|---|---|
| retrieval baseline + ablations | `results/eval_report.md`, `results/baseline.json` |
| refusal gate θ = 0.13 calibration story | `results/calibration.md` |
| fr-11 diagnosis: what hybrid loses, why | `results/fr11_diagnosis.md` |
| in-process latency (hybrid 0.60 ms mean) | `results/latency.md` |
| NFR-01: burst PASS 18.19 ms; saturation soak PASS 22.88 ms; interactive soak PASS at 10 users, 0 shed | `results/bench.md`, `results/soak.md`, `results/soak-interactive.md` |
| robustness (gate, not retrieval, is the bottleneck) | `results/robustness.md` |
| handover proof (this runbook, §1) | `results/handover.md` |
| stage-2 encoder delta (dense 0.75 → 1.00, answer rate 0.29 → 0.88) | `results/embeddings.md` |
| stage-2 reranker, held out by document (0.90, not adopted) | `results/rerank.md` |
| safety suite: injections, tenant probes, log audit, degraded mode | `results/safety.md` |
| out-of-sample sets (v2, v3, v4, v5): retrieval generalises, the refusal gate does not | `results/holdout.md` |
| second refusal signal: v3 0.50 → 0.67, v2 0.17 → 0.33, no answers lost | `results/support.md` |
| corpus-derived expansion: fitted 2.5, v1 answer 0.96 → 1.00 but v3 refusal 0.67 → 0.50, not adopted | `results/expansion.md` |
| second session of the same load curve (17.35 ms p95 at 10 users, 219 of 5,000 shed at 50) | `results/bench-second-session.md` |
| soak through a live ingest (10 min at 10 users, p95 23.70 ms, 30 appends, 0 shed, 0 failures) | `results/soak-writer.md` |
| a revision, a deletion and a re-ingest under load: one writer change every 5 s for 2 min at 10 unpaced users, 24 dated revisions (0 failures, p95 28.16 ms, 23 `revise` reload outcomes), 24 deletions of a 30-document pre-ingested pool (0 failures, p95 30.46 ms, 23 `prune`) and 24 same-date re-ingests with changed text (0 failures, p95 26.93 ms, 23 `reingest`, 92,183 requests served, 0 shed), 0 rebuilds in all three | `results/soak-revise.md`, `results/soak-delete.md`, `results/soak-reingest.md` |
| control for that soak: the same writes into a tenant nobody reads (p95 28.18 ms, served corpus unchanged) - above the writer in that session, which the report shows is host variance rather than a cost of writing | `results/soak-writer-control.md` |
| the view-size arm: the same 48 documents held still (p95 24.67 ms); the three arms bracket the tail and do not divide it, see the report | `results/soak-pregrown.md`, `results/soak.md` |
| the reload path measured directly and then moved off the request path (M29 counters: 600 calls, 1,793 ms after M30's corpus version and 3,031 ms before; M31: on its own thread per tenant, 0.0 ms per request; also on `/v1/metrics`) | `results/soak-writer.md`, `results/soak-interleaved.md` |
| the three soak arms repeated and rotated, nine runs of ten minutes (control 22.93, writer 24.80, pre-grown 33.12 ms median; the split is dropped, the view-size term alone is separated) | `results/soak-interleaved.md` |
| copy-on-write growth: the checker builds a new view and the index swaps it, so a reader never iterates a list being extended (2.36 ms median per extend at 34->64 chunks; two ten-minute writer soaks on the final code, 0 shed and 0 failures in both, 29 extents on the thread, p95 29.04 then 23.76 ms — the first session's tail was the host, not the copy) | `results/soak-writer-cow.md`, `results/soak-writer-cow-r2.md`, `src/atlas/retrieval/grow.py` |
| the nine rotated soak arms re-run on the shipped index, under new stems so the pre-M32 report stands (control 22.47, writer 24.14, pre-grown 30.33 ms median, every range overlapping; the split is dropped again, and the earlier pairwise gap between writer and pre-grown did not reproduce) | `results/soak-interleaved-cow.md` |
| what a copy-on-write grow costs in memory at 10k chunks: 39.5 MB held for a 510 ms median — the 39.3 MB vector matrix itself — released inside the round; the first grow leaves 19.8 MB (warm-up), later rounds 0.3-1.7 MB | `results/memory.md` |
| resident memory under load: 10 minutes at 10 users through a live ingest, serving process 38.7 → 49.9 MB (+22.6 KB per 1,000 requests), 0 shed, 0 failures | `results/soak-writer-mem.md` |
| where that climb came from: the same ten minutes with no writer reads 38.2 → 43.1 MB, flat after minute 1 (+0.05 MB/min against the writer's +0.68), so 5.7 MB tracks the corpus growing to 48 documents (0.19 MB per append) and 5.1 MB is warm-up | `results/soak-control-mem.md`, `results/memory-attribution.md` |
| the smallest p95 difference this machine resolves: five 5-minute repeats of one arm read 22.07-22.84 ms (sd 0.28, floor 0.40 ms at 5 runs), while the nine 10-minute arms need 8.19 ms at 3 rounds — which is why the writer/view-size split was dropped, its pairs being 1.67-7.86 ms | `results/noise-floor.md` |
| the same question at 10 minutes: five 600 s repeats read 38.81 → 20.65 ms across a set that sat idle 27.4 h before its first run (sd 7.80, floor 17.68 ms at 3 runs), and its last three back-to-back repeats spanned 1.27 ms (floor 1.49 ms) — so the nine arms' 3.61 ms spread is the session moving over a long run, not run-to-run noise | `results/noise-floor-600.md` |
| the same arm back to back in one continuous session: five 600 s repeats read 20.96 → 21.89 ms, median 22.32, sd 0.59, range 1.38 — the gap-free floor is 1.34 ms at 3 runs (0.86 at 5), 6.1x tighter than the nine rotated arms' 3.61 ms spread, which is why their pairs keep 8.19 ms | `results/noise-floor-600-continuous.md` |
| answer selection: topic-list answers 8 → 0, top-1 from the right document 20/24 · 12/12 · 11/12 | `results/answer_selection.md` |
| fusion depth: offline hybrid 0.88 → 0.92 (NFR-04 met), and the FR-11 counterfactual | `results/fusion.md` |
| phrase-level novelty on a fresh v4 set: refused, it also refuses answerable questions | `results/phrase.md` |
| HTTP contract: 15 probes, live server, four documented failures, all PASS | `results/api_contract.md` |
| deliberate overload: 84.0% shed at 4 slots, served p95 79.05 ms, liveness 200 throughout | `results/overload.md` |
| worker processes: 1/2/4 behind one port, p95 24.96 → 5.10 ms, 378 → 587 rps | `results/workers.md` |
| exact cache: 90.0% hits on a repeat mix, 1.64 ms vs 2.39 ms, tenant and date probes | `results/cache.md` |
| incremental growth: 34 / 1k / 10k chunks, cold start 47.8 ms → 12.9 s, append 27 / 84 / 575 ms — 19.7× cheaper than the rebuild beside it | `results/scale.md` |
| incremental revise, delete and re-ingest: 34 / 1k / 10k chunks, revise 13 / 20 / 344 ms, delete 3 / 14 / 215 ms and re-ingest 4 / 19 / 242 ms — 36.2×, 58.0× and 78.8× under the rebuild measured beside each, and the pruned and re-ingested views' top 5 match a fresh build's at 1k and 10k | `results/scale-m39.md`, `results/scale-m43.md` |
| tombstone compaction: a 10% deletion and a 10% re-ingest at 34 / 1k / 10k chunks leave 4 / 210 / 2,010 dead vector rows; `compact()` rebuilds the live rows in 44 / 1,064 / 11,099 ms and reclaims 0.02 / 0.86 / 8.23 MB, 0 tombstones left | `results/compact.md` |
| vector rows shared instead of copied at 10,050 chunks: a grow holds **0.0 MB against 39.5 MB** (the 39.3 MB matrix) over ten grows, at a grow cost of 332.2 ms against 344.5 ms, and the request p95 moves **-0.73 ms** inside a **0.84 ms** floor on ten paired differences — the memory is a reading, the request path is only bounded; on the request path itself (M42) `ATLAS_SHARED_REFRESH` is read at boot, so two rounds swap the arms between two servers and the crossover gives a grow cost of **-0.05 ms inside a 0.05 ms floor** (p95 22.24 vs 22.30 ms, ~58,000 paired requests per round, 0 failures) | `results/copy-rows-paired.md`, `results/load-rows.md` |
| Determinism: the eval command run twice, 0 differences (NFR-15) | `results/determinism.md` |

### Capacity knobs (M23/M24)

| variable | default | meaning |
|---|---:|---|
| `ATLAS_MAX_INFLIGHT` | 32 | requests served at once |
| `ATLAS_MAX_WAITING` | 64 | requests allowed to wait for a slot |
| `ATLAS_ADMISSION_WAIT_MS` | 25 | how long a waiter waits before `503 OVERLOADED` |
| `ATLAS_CACHE_SIZE` | 256 | exact-answer cache entries per process; 0 disables it (the load reports set 0) |
| `ATLAS_SHARED_REFRESH` | 0 | M42: grow the vector rows as shared blocks instead of copying (a server holds one arm, so the report swaps it between two); production stays the copy |
| `ATLAS_RELOAD_MS` | 1000 | how often a serving process checks the store for an ingest; 0 disables the check. The check is one row read of a trigger-maintained `corpus_version`, not a re-hash of the corpus, and since M31 it runs on one background thread per tenant rather than on whichever request arrived first in the interval |

`atlas.cli serve --workers N` runs N processes behind one listening socket (the portable form of
`SO_REUSEPORT`; Windows has no such option). Each worker has its own store, index, admission bound
and metrics, so `/v1/metrics` describes **one** worker and `pid` in `/v1/healthz` says which one
answered. A bad numeric value in any of the variables above refuses to start, naming the variable.

## 3. Known limitations (state them, do not hide them)

- **Answer rate is low by design**: the safety-first gate θ = 0.13 refuses
  reworded/misspelled variants even when retrieval found the right document
  (see `results/robustness.md`). The fix is real embeddings, not gate tuning.
- **NFR-04 was missed and is now met for hybrid**: 0.9167 against the 0.90 target. It was 0.8750
  because fusion pooled 50 documents per retriever, so a document outside both top-10s could
  outrank a strong single-retriever hit; fusing at operating depth fixed it (`results/fusion.md`).
  Sparse still leads by one question (0.9583), which is the amended FR-11 bar and is stated as
  such rather than rounded away.
- **The refusal gate does not generalise**: theta was fitted to six unanswerable
  questions, where it scored 1.0000. On the sets written afterwards it scores
  **0.3333** (v2), **0.5000** (v3, v4) and **0.3667** on v5's thirty unanswerable
  questions - the classes overlap, and no theta in the grid separates them
  (`results/holdout.md`). v5 is the number to quote: at n=30 one question moves it by 3.3
  points, and its 95% interval is [0.219, 0.545]. Clients should read the `confidence` field
  rather than treat "answered" as "supported".
- **The second signal helps, and does not close the gap**: vocabulary novelty lifts v3
  refusal to **0.6667**, v2 to **0.3333** and v5 to **0.5000** with no answerable question
  refused on any set (`results/support.md`, ADR-0008, `results/holdout.md`). On v5 that is
  15 of 30 questions, so it is a real move rather than one question; it still leaves half
  the set answered. It cannot see a question whose every word
  the corpus uses (v3-018, "sports scholarship"), and it dilutes on wordy phrasings (v3-014).
  The floor is fitted to 18 documents / 1,027 terms: a tenant with far fewer documents must
  re-fit it. M17 tried the next rung - word pairs instead of words - on a freshly written v4
  set: it refuses every unanswerable question **and** three of twelve answerable ones, because
  question phrasing is not corpus phrasing at either level (`results/phrase.md`, ADR-0011). Not
  adopted. FR-17 stays open, and the next candidate is a semantic check this project rules out of
  scope rather than a third vocabulary rule.
- **Single-node, single-process**: stdlib `ThreadingHTTPServer`, SQLite storage.
  No containers, no cloud, per project constraint. The documented scale limit
  is ~10k chunks (NFR-03); beyond that, ANN storage.
- **Not deployed**: the API has no deployment I/O here; the deepening work
  (stage 2) replaces the hashed-TF-IDF embedder seed with a real model.
- **Answer selection no longer returns a topic list, and the ranking underneath is still wrong**:
  a chunk merges several sections, so a document's opening summary ("Minimum attendance
  requirements, condonation rules, ...") out-scored the sentence holding the figure, because it
  repeats more query words. A structural guard - three or more list items, no digit, no finite
  verb, disqualified only when another sentence matches a query term - removed all eight such
  answers across the three frozen sets (`results/answer_selection.md`, ADR-0009). What it cannot
  fix: the top-1 passage comes from the labelled document for only 18/24, 10/12 and 11/12
  questions, so an answer can still be extracted from the wrong document. recall@10 is 1.0000
  there, which makes that an FR-11 ranking defect rather than a selection one. The adoption rule
  written first ("no coverage lost") was mis-specified - a topic list covers more query words
  precisely because it lists them - and the correction is recorded in the report, not quietly
  dropped.

## 4. Stage-2 roadmap in one paragraph

1. ~~replace the TF-IDF embedder with a real sentence model~~ **done (M7)**: dense
   recall@10 0.75 → 1.00, gate answer rate 0.29 → 0.88 at refusal 1.00 with theta
   re-calibrated to 0.31 for the new score scale (`results/embeddings.md`). The delta
   was reported against the frozen set and nothing was tuned to it;
2. train the reranker on a document-held-out split — **attempted in M8 and not adopted**:
   pointwise and pairwise fits both reached 0.90 on the ten held-out questions against
   dense-only 1.00, so the blend still ships and FR-11 stays open (`results/rerank.md`).
   The next honest attempt needs a larger labelled set, not more feature engineering on
   twenty-four questions;
3. generative synthesis behind a source-verification gate, one paragraph max,
   refusal preserved end-to-end;
4. the M6 answer-rate and θ story re-measured and re-reported against the
   stage-2 numbers, with a widened golden set only as an appended v2.

## 5. What is left, and what it would cost

`docs/18-performance-plan.md` ends at **M34**: every phase it lists has shipped and its definition of
done is met, most recently by the memory sampling that gave the leak sentence a reading and the copy
a price (`results/memory.md`, `results/soak-writer-mem.md`) and by the noise floor that says which
p95 differences this machine can call at all (`results/noise-floor.md`). **Nothing in the table below is a committed phase** — these are
the open items from §3 and §4, with the effort the plan documents already carry, listed so the
remainder can be priced instead of inferred from the limitations register.

| Remaining item | Why it is still open | Estimated effort | Estimate source |
|---|---|---|---|
| Generative synthesis behind a source-verification gate (one paragraph, refusal preserved) | L1: FR-17 refusal accuracy 0.3667 on v5's 30 unseen-topic questions, which needs entailment the extractive design does not have. Also L4, and §4 item 3 | 12 h | `docs/09` §4 "LLM + verifier 12 h" |
| Deployment: TLS, a proxy and a host | L14: no TLS or proxy in the measured path, and the API is not deployed. The identity and backup halves of this item shipped in M35 (`ATLAS_API_TOKENS`, `results/tenancy.md`) and M36 (`atlas backup --keep`), but a restore is manual and nothing schedules the copy (L9) | 8 h minus the shipped half | `docs/09` §4 "ops 8 h" |

One item has left this table since it was written: prompt-injection defence (NFR-10) was listed as
"nothing in `results/` measures it yet", which was already stale - `python -m eval.safety` blocks
**40/40** attacks with the guard alone and end to end, with **0** false positives on the frozen
set (`results/safety.md`, M16), so NFR-10 is measured and is no longer a remaining item.

Two items have left this table: NFR-10 is measured (`results/safety.md`), and the state machine
shipped as `src/atlas/fsm.py` - the states the extractive path already walked, recorded on
`Answer.flow` and carried in the response, with an illegal move refused (`tests/test_fsm.py`). It
adds no step and no loop, because a second pass needs the verifier and the generator that FR-17 is
still waiting for.

The reranker row has left too, and it was measured rather than declared: fitting on **39** labelled
questions instead of 14 moves nothing - every learned variant ties the blend at **0.9545** against
dense-only **1.0000** on the same 22 held-out questions (`results/rerank-large.md`), so labels were
not the missing lever and the 8 h this row carried is spent as a negative result.

The vector-row copy row has left too, and it was measured rather than scheduled: `SharedRows`
keeps the rows as blocks and `refresh(shared=True)` appends one, so at **10,050 chunks** a grow
holds **0.0 MB against 39.5 MB** for the copy - the 39.3 MB matrix - over ten grows, and the
grow itself costs 332.2 ms against 344.5 ms (`results/copy-rows.md`,
`results/copy-rows-paired.md`, M40). The first report measured the arms in long sequential
blocks, so it could not resolve the request path; the interleaved re-measurement bounds it at
**-0.73 ms inside a 0.84 ms** floor, the 95% interval on ten paired differences (p95 reads
42.28 ms after a shared grow against 42.36 ms after a copied one), so the 39.5 MB is a reading
and the tail is only bounded. The default stays the copy, because every committed latency
report belongs to the code that takes it and no load report has run against a shared grow.

The incremental revise/delete row has left too, and it was measured rather than scheduled: a
revised document costs **344 ms** and a deletion **215 ms** at 10,053 chunks against the
**12,452 ms** rebuild measured beside them in the same run (36.2× and 58.0×,
`results/scale-m39.md`), and the pruned view's top 5 matches a fresh build's at 1k and 10k.
The re-ingest at an unchanged effective date was patched too (M43): **242 ms** against
the **19,103 ms** rebuild measured beside it in the same run (78.8×,
`results/scale-m43.md`). The rows a tombstone or a re-ingest holds are reclaimed by compaction (M45): at
10,053 chunks a 10% deletion and a 10% re-ingest left 2,010 dead vector rows
(8.23 MB) of the 11,058 held, and rebuilding the 9,048 live rows reclaimed them in
11,099 ms with 0 tombstones left (`results/compact.md`) — the cold start's cost,
scheduled by nobody. What is left of that row is the baked-in idf, L21.

The two remaining sourced stage-2 items total **20 h**: 10-12 focused sessions, or roughly three part-time
weeks at the 3-4 h/day rate in `docs/09` §6, with the reranker retry and the two conditional items
adding about a week if taken on. Two caveats belong with the numbers. The generative stage is the one
item `docs/18` deliberately excludes — it "would make every latency number in `results/`
incomparable" — so taking it on opens a new results namespace with its own reports rather than
extending M32. And only the `docs/09` hours are the project's own estimates: the revise/delete row
has no estimate anywhere in the repo, so none is invented for it here.
