# A re-ingest while the service answers — under load (L21, M44)

Command: `python -m bench.soakwrites --mode reingest` · commit `74eef40` · platform: Windows-11-10.0.26300-SP0

10 unpaced users for 120 s against a real `ThreadingHTTPServer` over the temporary corpus, one client process per user with a persistent keep-alive connection. A writer on its own connection makes one change every 5 s: the same document's title and effective date are held and its text is re-ingested, so the chunk ids stay and the text changes.

| metric | value |
|---|---|
| requests | 92183 |
| served | 92183 |
| shed | 0 |
| failures | 0 |
| p50 ms | 10.73 |
| p95 ms | 26.93 |
| p99 ms | 38.43 |
| effective rps | 768.2 |
| writes | 24 |
| write errors | 0 |
| write p95 ms | 42.368 |
| served corpus, documents | 19 -> 19 |
| served corpus, chunks | 37 -> 37 |
| reloads on the thread | 117 |
| reload outcomes | none 94, reingest 23 |

Verdict: **PASS** — the service kept answering while its corpus changed, and the patched path is the one the reload thread took.

## Interpretation

- **The write holds under load.** 24 changes were applied while 92183 requests were answered, with **0 failures** and **0 shed**, and the tail read **26.93 ms** against the 50 ms target. That is the reading L21 did not have: the re-ingest was measured in one process (`results/scale-m43.md`), not under load.
- **The patched path is the one that ran.** The reload thread took **23 reingest** outcomes for 24 writes, and the outcomes were none 94, reingest 23. No write fell back to a rebuild, which is what makes this the re-ingest path rather than a rebuild measured with a different name.
- **What still moves the whole view.** Nothing in this mode does: the reload thread took the patched outcome above and no `rebuild`, so the write that used to rebuild — an unchanged date with changed text — is patched here too.
- **One arm, so no paired difference.** This is one session, compared with `results/soak-writer.md` only as a reading from another ten minutes on the same machine: the host moves between sessions (`results/noise-floor.md`), and nothing here is interleaved against the append soak. What transfers is the shape — a write under load keeps the tail and the failures where the append soak found them.
- **What is not measured.** The dense half still carries the idf the view was built with (L21), and a tombstone — including the rows a re-ingest replaces — keeps its slots and vector rows until the next rebuild (compaction). This run prices neither.

