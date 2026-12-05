# A deletion while the service answers — under load (L21, M41)

Command: `python -m bench.soakwrites --mode both` · commit `54ae1a1` · platform: Windows-11-10.0.26300-SP0

10 unpaced users for 120 s against a real `ThreadingHTTPServer` over the temporary corpus, one client process per user with a persistent keep-alive connection. A writer on its own connection makes one change every 5 s: one of 30 generated documents ingested before the run is tombstoned, so the reload thread sees deletions alone and the served corpus never reaches empty.

| metric | value |
|---|---|
| requests | 82040 |
| served | 82040 |
| shed | 0 |
| failures | 0 |
| p50 ms | 11.93 |
| p95 ms | 30.46 |
| p99 ms | 43.71 |
| effective rps | 683.6 |
| writes | 24 |
| write errors | 0 |
| write p95 ms | 10.747 |
| served corpus, documents | 48 -> 24 |
| served corpus, chunks | 124 -> 52 |
| reloads on the thread | 117 |
| reload outcomes | none 94, prune 23 |

Verdict: **PASS** — the service kept answering while its corpus changed, and the patched path is the one the reload thread took.

## Interpretation

- **The write holds under load.** 24 changes were applied while 82040 requests were answered, with **0 failures** and **0 shed**, and the tail read **30.46 ms** against the 50 ms target. That is the reading L21 did not have: the revision and deletion paths were measured in one process, not under load.
- **The patched path is the one that ran.** The reload thread took **23 prune** outcomes for 24 writes, and the outcomes were none 94, prune 23. No write fell back to a rebuild, which is what makes this the closed-window and tombstone path rather than a rebuild measured with a different name.
- **One arm, so no paired difference.** This is one session, compared with `results/soak-writer.md` only as a reading from another ten minutes on the same machine: the host moves between sessions (`results/noise-floor.md`), and nothing here is interleaved against the append soak. What transfers is the shape — a write under load keeps the tail and the failures where the append soak found them.
- **What is not measured.** The dense half still carries the idf the view was built with (L21), a re-ingest at an unchanged effective date still rebuilds, and a tombstone keeps its rows until the next rebuild — this run prices none of those.

