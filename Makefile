# Atlas — one-command local engineering targets (ATL-EDD-001 s.2)
# setup / eval / serve land with code in M2, M3 and M5; absent targets are not
# pretended here.

PY ?= python3
VENV_PY ?= $(PY)
# on a Windows checkout the venv interpreter is .venv/Scripts/python.exe;
# on Unix .venv/bin/python - set VENV_PY accordingly when using venv targets.

.PHONY: corpus lint limits test eval embed ablation holdout support answer-selection fusion phrase api-contract determinism temporal perf safety bench soak soak-interactive soak-writes compact load-rows dashboard trace gate gate-demo obs ci-log check ci setup ingest serve handover tenancy backup restore rerank-large scale-m39 copy-rows copy-rows-paired

corpus:
	$(PY) scripts/check_corpus.py

lint:
	$(PY) -m ruff check .

limits:
	$(PY) scripts/check_limits.py

test:
	$(PY) -m pytest

eval:
	$(PY) -m eval.run_eval

# stage-2 layer 1 (M7): the measured delta of a real encoder vs the hashed stand-in
embed:
	$(PY) -m eval.embeddings

# M10: five configurations x two encoders, with control arm and confidence intervals
ablation:
	$(PY) -m eval.ablation

# M11: out-of-sample set; fit on v1, decide on v2 (never the reverse)
holdout:
	$(PY) -m eval.holdout

# M14: second refusal signal; floor fitted on v1, adopted only if v3 improves with no lost answers
support:
	$(PY) -m eval.support

# M15: answer selection - is the returned sentence the document's topic list instead of its rule?
answer-selection:
	$(PY) -m eval.answer_selection

# M16: fusion depth, and the counterfactual that shows what meeting FR-11 literally requires
fusion:
	$(PY) -m eval.fusion

# M17: phrase-level novelty, judged on the appended v4 set
phrase:
	$(PY) -m eval.phrase

# M18: probe every documented HTTP route against a live server (FR-20..FR-23)
api-contract:
	$(PY) -m eval.api_contract

# M20: NFR-15 - the eval command run twice, diffed field by field (0 differences or exit 1)
determinism:
	$(PY) -m eval.determinism

# M35: per-token tenancy (NFR-09) - the same requests with the shared token and with the map
tenancy:
	$(PY) -m eval.tenancy

# M38: the reranker on a larger labelled split - does more data change M8's decision?
rerank-large:
	$(PY) -m eval.rerank_large

# M36: one consistent copy of the database, rotated to the newest seven (L9)
backup:
	$(VENV_PY) -m atlas.cli --db data/atlas.db backup

# M36: put a copy back and verify it by reopening -- replaces data/atlas.db, deliberately
restore:
	$(VENV_PY) -m atlas.cli --db data/atlas.db restore --from $(FROM) --force

# M21: FR-29/FR-30 - dated questions against versioned revisions; fails on any future leak
temporal:
	$(PY) -m eval.temporal

# M22: the retrieval path before/after, two arms in one run; fails if the arms disagree
perf:
	$(PY) -m bench.perf

# M25: the exact cache - hit rate, latency by state, tenancy and date probes
cache:
	$(PY) -m bench.cache

# M26: cold start, query and ingest cost at 34 / 1k / 10k chunks
scale:
	$(PY) -m bench.scale

# M39: the same levels with a revised document and a deletion priced beside the rebuild
scale-m39:
	$(PY) -m bench.scale --out scale-m39

# M40: sharing the vector rows instead of copying the matrix, priced in memory and p95
copy-rows:
	$(PY) -m bench.copyrows

# M40 again, arms interleaved: the floor is the paired spread, not two sequential blocks
copy-rows-paired:
	$(PY) -m bench.copyrows --out copy-rows-paired

# M41: a revision and a deletion while the service answers - L21's under-load half
soak-writes:
	$(PY) -m bench.soakwrites

# M42: the shared grow on the request path, two servers with the arms swapped per round
load-rows:
	$(PY) -m bench.loadrows

# M45: the rebuild that reclaims a tenant's tombstones, weighed against the rows it held
compact:
	$(PY) -m bench.compact

# stage-2 layer 2 (M9): injection suite, tenant probes, log audit, degraded mode
safety:
	$(PY) -m eval.safety

# M10: latency curve at 1/10/50 users, then a 30-minute soak at the NFR-01 operating point
bench:
	$(PY) -m bench.sweep

soak:
	$(PY) -m bench.sweep --soak-seconds 1800 --users 10

# M11: the same 10 users with 100 ms think time, i.e. people rather than a saturation test
soak-interactive:
	$(PY) -m bench.sweep --soak-seconds 900 --users 10 --think-ms 100

# M10: the dashboard is generated from results/*.json, so it cannot drift from the reports
dashboard:
	$(PY) scripts/dashboard.py

trace:
	$(PY) scripts/trace_sample.py

gate:
	$(PY) -m eval.run_eval --gate

gate-demo:
	$(PY) scripts/ci_gate_demo.py

# M48: the observability surface - live counters, the scrape text, and whether every series
# the committed Grafana dashboard queries is actually exported
obs:
	$(PY) scripts/obs_report.py --out observability-m48

# M48: the CI log as committed evidence, read from the run itself rather than typed in
ci-log:
	$(PY) scripts/ci_log.py

check: lint limits corpus test

# same steps as .github/workflows/ci.yml, in the same order: a gate that only exists
# in the workflow is not a gate anyone can run before pushing.
ci: check gate safety

# FR-28 one-command path (the clean-clone proof in M5 of the plan / our M6):
setup:
	$(PY) -m venv .venv
	$(VENV_PY) -m pip install -e .

ingest:
	$(VENV_PY) -m atlas.cli --db data/atlas.db ingest corpus/campus

serve:
	$(VENV_PY) -m atlas.cli --db data/atlas.db serve

handover:
	$(PY) scripts/repro_clone.py

expansion:
	$(VENV_PY) -m eval.expansion

# the eval gate runs in CI against results/baseline.json (ATL-EDD-001 s.7);
# product-side theta calibration lands in M4 with the answer path.
