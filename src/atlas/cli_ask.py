"""The CLI's reads: ask, ask raw, and stats (FR-13..FR-17, FR-29).

Split out of `cli.py` so each file keeps one responsibility inside the 200-line
ceiling: `cli.py` parses and dispatches, and this module owns what reads.
"""

from __future__ import annotations

from .answer import answer_query
from .config import SETTINGS
from .retrieval import HybridIndex
from .store import Store


def ask(args) -> int:
    store = Store(args.db)
    try:
        if args.raw:
            ask_raw(args, store)
            return 0
        answer = answer_query(
            HybridIndex(store),
            args.query,
            tenant_id=args.tenant,
            mode=args.mode,
            as_of=args.as_of,
        )
    finally:
        store.close()
    if answer.refused:
        print("REFUSED - no grounded answer; citations withheld "
              f"(confidence={answer.confidence:.2f}, theta={SETTINGS.theta:.2f}, "
              f"reason={answer.refusal_reason or 'unspecified'})")
        if answer.effective_from:
            print(f"this rule is not in force on {answer.as_of}; "
                  f"the revision that answers it took effect {answer.effective_from}")
        return 0
    print(answer.text)
    for citation in answer.citations:
        print(f"\n[citation] {citation.title} - {citation.section} ({citation.doc_id})")
    print(f"confidence={answer.confidence:.2f} mode={answer.mode} "
          f"timings={answer.timings_ms}")
    return 0


def ask_raw(args, store: Store) -> None:
    """Passage listing mode: retrieval debugging, unchanged from M2/M3 behaviour."""
    index = HybridIndex(store)
    passages = index.search(args.query, tenant_id=args.tenant, k=args.k, mode=args.mode)
    if not passages:
        print("no passages")
        return
    print(f"mode={args.mode} k={args.k} tenant={args.tenant!r}\n")
    for passage in passages:
        print(f"[{passage.rank}] score={passage.score:+.4f} "
              f"{passage.title} -- {passage.section}")
        snippet = " ".join(passage.text.split())[:120]
        print(f"      {snippet}{'...' if len(passage.text) > 120 else ''}")


def stats(args) -> int:
    store = Store(args.db)
    try:
        counts = store.stats(tenant_id=args.tenant)
    finally:
        store.close()
    print(f"tenant={args.tenant!r} documents={counts['documents']} chunks={counts['chunks']}")
    return 0
