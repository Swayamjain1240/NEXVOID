"""Copy-on-write growth for a tenant view (M26, M32).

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

The limit is stated rather than hidden. Existing vectors keep the idf they were built with,
because hashed TF-IDF bakes corpus idf into the row, and appending a document moves every idf a
little. `results/scale.md` measures whether that changes a ranking, and L21 records the gap.
Removal or a revision window change is not patched here at all - `HybridIndex.refresh` rebuilds
in that case, because a window is not something a posting list can forget.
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
from .sparse import BM25Index
from .view import TenantView
from .windows import WindowMask


def grown_view(view: TenantView, new_chunks: list[StoredChunk]) -> TenantView:
    """The same view plus `new_chunks`, as a new object; `view` is left untouched (M32).

    A shallow copy carries the settings and anything this function does not replace; every
    attribute that describes the corpus is replaced with a copy that includes the new chunks.
    """
    grown = copy.copy(view)
    start = len(view._chunks)
    grown._chunks = view._chunks + list(new_chunks)
    grown._index_of = dict(view._index_of)
    for offset, chunk in enumerate(new_chunks):
        grown._index_of[chunk.chunk_id] = start + offset

    texts = [chunk.text for chunk in new_chunks]
    # the idf sweep lands on a new index, so a search running on `view` keeps a consistent
    # postings/idf pair - the in-place version could be read between clear() and update()
    grown._sparse = BM25Index.grown(view._sparse, texts)
    grown._embedder = build_embedder(
        view._settings.embedder_kind, grown._sparse.idf, settings=view._settings
    )
    grown._matrix = np.vstack([view._matrix, grown._embedder.embed(texts)])

    tokens, pairs = list(view._tokens), list(view._pairs)
    features = dict(view._features)
    for offset, chunk in enumerate(new_chunks):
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
    # computed before the ingest would keep being served after it
    grown.corpus_hash = corpus_fingerprint(grown._chunks)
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
