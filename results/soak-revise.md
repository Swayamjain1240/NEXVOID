# A revision while the service answers — under load (L21, M41)

Command: `python -m bench.soakwrites --mode both` · commit `54ae1a1` · platform: Windows-11-10.0.26300-SP0

10 unpaced users for 120 s against a real `ThreadingHTTPServer` over the temporary corpus, one client process per user with a persistent keep-alive connection. A writer on its own connection makes one change every 5 s: the same document's window is closed with a next revision beside it, the title held and the effective date moved one day per revision.

| metric | value |
|---|---|
| requests | 88768 |
| served | 88768 |
| shed | 0 |
| failures | 0 |
| p50 ms | 11.07 |
| p95 ms | 28.16 |
| p99 ms | 40.27 |
| effective rps | 739.7 |
| writes | 24 |
| write errors | 0 |
| write p95 ms | 33.825 |
| served corpus, documents | 18 -> 19 |
| served corpus, chunks | 34 -> 106 |
| reloads on the thread | 117 |
| reload outcomes | none 94, revise 23 |

Verdict: **PASS** — the service kept answering while its corpus changed, and the patched path is the one the reload thread took.

## Interpretation

- **The write holds under load.** 24 changes were applied while 88768 requests were answered, with **0 failures** and **0 shed**, and the tail read **28.16 ms** against the 50 ms target. That is the reading L21 did not have: the revision and deletion paths were measured in one process, not under load.
- **The patched path is the one that ran.** The reload thread took **23 revise** outcomes for 24 writes, and the outcomes were none 94, revise 23. No write fell back to a rebuild, which is what makes this the closed-window and tombstone path rather than a rebuild measured with a different name.
- **One arm, so no paired difference.** This is one session, compared with `results/soak-writer.md` only as a reading from another ten minutes on the same machine: the host moves between sessions (`results/noise-floor.md`), and nothing here is interleaved against the append soak. What transfers is the shape — a write under load keeps the tail and the failures where the append soak found them.
- **What is not measured.** The dense half still carries the idf the view was built with (L21), a re-ingest at an unchanged effective date still rebuilds, and a tombstone keeps its rows until the next rebuild — this run prices none of those.

