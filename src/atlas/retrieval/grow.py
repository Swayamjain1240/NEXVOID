"""Copy-on-write growth, revision and deletion for a tenant view (M26, M32, M39).

`TenantView.__init__` builds BM25, the vector matrix, the token caches and the ranker features
from every chunk. When a document is ingested only the new chunks are new, so this module reuses
everything already computed: an ingest costs O(new chunks) plus BM25's idf sweep over the
vocabulary, instead of O(corpus).

M31 put that ingest on a background thread, which turned an old habit into a race: the thread
extended lists and cleared an idf dict *in place* while request threads were iterating the same
view. So M32 builds a **new** view instead and the index swaps the pointer. A request that
already holds the old view finishes against a structure nothing writes to; the next request sees
the new one. Only the containers an append touches are copied - the vector rows are read through
`np.vstack`, which already produces a new array, and the posting lists of terms no new chunk uses
are shared rather than copied.

M39 patches the two changes that used to fall back to a rebuild. A **closed revision window**
is the same chunks with a new `valid_to`, so the row is replaced in place and the chunk is not
re-tokenised or re-embedded; the revision itself is an append beside it. A **deletion** is a
tombstone: the chunk's slot and its postings stay, the index keeps a live set that never ranks
them, and BM25's document frequencies are decremented by the removed chunks - O(removed tokens)
plus the O(vocabulary) idf recomputation an append already pays. Reclaiming a tombstone's rows
is compaction, i.e. a rebuild, and is not done here.

M40 takes L23's last item: a grow can keep the vector rows as blocks shared with the
view it grew from (`SharedRows`) instead of `np.vstack`, so no second 39.5 MB matrix is
allocated at 10k chunks. Scoring then pays one dot per block, priced in
`results/copy-rows.md`. The default stays the copy, so every committed latency number
still belongs to the code that produced it.

M43 patches the last write that used to rebuild: a **re-ingest at an unchanged effective
date**, where the chunk id stays and its text changes. Neither a posting list nor a vector row
is rewritten in place. The old rows are tombstoned exactly as a deletion's are and the new
rows are an append beside them, so the live set skips the old text and the new text is
scored; BM25 forgets the old document frequencies and adds the new ones in one sweep. The
other limit is unchanged from M26: existing vectors keep the idf they were built with, because
hashed TF-IDF bakes corpus idf into the row. L21 records the approximation and
`results/scale-m39.md` and `results/scale-m43.md` price the writes.
"""

from __future__ import annotations

import copy

import numpy as np

from ..store import StoredChunk
from ..text.tokenize import bigrams, tokenize
from .confidence import Confidence
from .embedder import build_embedder
from .fingerprint import corpus_fingerprint
from .learned import build_reranker
from .rows import SharedRows, matrix_of
from .sparse import BM25Index
from .view import TenantView
from .windows import WindowMask


def grown_view(
    view: TenantView,
    new_chunks: list[StoredChunk],
    *,
    rewritten: list[StoredChunk] = (),
    removed: frozenset[str] = frozenset(),
    reingested: list[StoredChunk] = (),
    shared: bool = False,
) -> TenantView:
    """The same view plus `new_chunks`, with `rewritten` windows, `removed` ids and
    `reingested` chunks applied (M39, M43).

    A shallow copy carries the settings and anything this function does not replace; every
    attribute that describes the corpus is replaced with a copy that includes the change. A
    rewritten chunk must share its id and its text with the row it replaces - only the window
    may differ - because neither a posting list nor a vector row is rebuilt here. A
    re-ingested chunk shares its id with an existing row and must *change* its text; its old
    row is tombstoned like a deletion's and the new text is appended beside it (M43).
    """
    grown = copy.copy(view)
    start = len(view._chunks)
    chunks = list(view._chunks)
    index_of = dict(view._index_of)
    for chunk in rewritten:
        position = index_of[chunk.chunk_id]
        if view._chunks[position].text != chunk.text:
            raise ValueError(f"{chunk.chunk_id!r} changed its text; that is a re-ingest")
        chunks[position] = chunk
    for chunk in reingested:
        position = view._index_of[chunk.chunk_id]
        if view._chunks[position].text == chunk.text:
            raise ValueError(f"{chunk.chunk_id!r} did not change its text; nothing to patch")
    added = list(new_chunks) + list(reingested)
    chunks += added
    grown._chunks = chunks
    for offset, chunk in enumerate(added):
        index_of[chunk.chunk_id] = start + offset
    grown._index_of = index_of
    removed_ids = set(removed) | {chunk.chunk_id for chunk in reingested}
    removed_positions = frozenset(view._index_of[chunk_id] for chunk_id in removed_ids)
    grown._removed = view._removed | removed_positions

    texts = [chunk.text for chunk in added]
    # the idf sweep lands on a new index, so a search running on `view` keeps a consistent
    # postings/idf pair - the in-place version could be read between clear() and update()
    if reingested:
        # M43: prune and append in one sweep, because the replaced row is both
        sparse = BM25Index.reingested(
            view._sparse,
            [view._chunks[idx].text for idx in sorted(removed_positions)],
            texts,
        )
    else:
        sparse = BM25Index.grown(view._sparse, texts) if added else view._sparse
        if removed_positions:
            # M39: the postings stay and the live set skips them; only idf has to move
            sparse = BM25Index.pruned(
                sparse, [view._chunks[idx].text for idx in sorted(removed_positions)]
            )
    grown._sparse = sparse
    grown._embedder = build_embedder(
        view._settings.embedder_kind, sparse.idf, settings=view._settings
    )
    if added:
        fresh = grown._embedder.embed(texts)
        if shared:
            # M40/L23: the rows are blocks kept by reference, so no second matrix is
            # alive while this grow runs; `rows.dense_scores` walks the blocks instead.
            base = view._matrix
            base = base if isinstance(base, SharedRows) else SharedRows.of(base)
            grown._matrix = base.appended(fresh)
        else:
            grown._matrix = np.vstack([matrix_of(view._matrix), fresh])
    else:
        grown._matrix = view._matrix

    tokens, pairs = list(view._tokens), list(view._pairs)
    features = dict(view._features)
    for offset, chunk in enumerate(added):
        position = start + offset
        ordered = tokenize(chunk.text)
        token_set, pair_set = set(ordered), set(bigrams(ordered))
        tokens.append(frozenset(token_set))
        pairs.append(frozenset(pair_set))
        features[position] = (
            token_set,
            pair_set,
            set(tokenize(chunk.title)),
            set(tokenize(chunk.section)),
        )
    grown._tokens, grown._pairs, grown._features = tokens, pairs, features
    grown._reranker = build_reranker(grown._sparse.idf, settings=view._settings)
    grown._reranker.attach_features(features)
    # the cache key carries the corpus fingerprint, so growth must move it or an answer
    # computed before the ingest would keep being served after it; a deletion removes no row,
    # so the tombstones go into the key instead (M39)
    grown.corpus_hash = corpus_fingerprint(grown._chunks, grown._removed)
    # the live set is one set difference, built here because a query would pay it per request
    live = view._live if view._live is not None else frozenset(range(start))
    live = (live - removed_positions) | frozenset(range(start, start + len(added)))
    grown._live = None if len(live) == len(chunks) else frozenset(live)
    # the date filter and the gate hold the same lists, so both are built over the new length;
    # that is O(chunks) over tuples, not the O(chunks) tokenisation this avoids
    grown.mask = WindowMask(grown._chunks, tokens)
    grown.confidence = Confidence(
        idf=grown._sparse.idf,
        matrix=grown._matrix,
        embedder=grown._embedder,
        index_of=grown._index_of,
        tokens=tokens,
        pairs=pairs,
        settings=view._settings,
    )
    grown._expander = None  # a PMI table fitted on the old corpus, rebuilt on next use
    return grown
