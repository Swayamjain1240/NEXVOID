"""One tenant's in-memory retrieval view: BM25, vectors, reranker (ATL-SwDD-001 s.6-s.7).

Split out of `hybrid.py` in M21; M22 caches the token sets and timings it already held.
"""

from __future__ import annotations

import numpy as np

from ..config import Settings
from ..expand import TermExpander
from ..interfaces import Passage
from ..store import StoredChunk
from ..text.tokenize import bigrams, tokenize
from .confidence import Confidence
from .embedder import build_embedder
from .fingerprint import corpus_fingerprint
from .fuse import rrf
from .learned import build_reranker
from .passages import to_passages
from .rows import dense_scores
from .sparse import BM25Index
from .timing import stamp, start
from .windows import WindowMask

# None means "every chunk": the caller did not ask about a date.
Allowed = frozenset[int] | None


class TenantView:
    """Built once per tenant from the store; every version is kept, not just the current one."""

    def __init__(self, chunks: list[StoredChunk], *, settings: Settings) -> None:
        self._settings = settings
        texts = [chunk.text for chunk in chunks]
        self._chunks = list(chunks)
        self.corpus_hash = corpus_fingerprint(self._chunks)  # M25: the cache key's corpus part
        self._index_of = {chunk.chunk_id: idx for idx, chunk in enumerate(self._chunks)}
        # M39: a deleted chunk keeps its slot (and its postings and vector row) so that no
        # index is renumbered; `_live` is the set a query may rank, and None means every slot.
        self._removed: frozenset[int] = frozenset()
        self._live: frozenset[int] | None = None
        self._sparse = BM25Index(texts, settings=settings)
        self._embedder = build_embedder(settings.embedder_kind, self._sparse.idf, settings=settings)
        self._matrix = self._embedder.embed(texts)
        self._reranker = build_reranker(self._sparse.idf, settings=settings)
        self._tokens: list[frozenset[str]] = []
        self._pairs: list[frozenset[str]] = []
        self._expander: TermExpander | None = None  # M27: built on first use, never at boot
        features: dict[int, tuple] = {}
        for idx, chunk in enumerate(self._chunks):
            ordered = tokenize(chunk.text)
            tokens, pairs = set(ordered), set(bigrams(ordered))
            self._tokens.append(frozenset(tokens))
            self._pairs.append(frozenset(pairs))
            # a set's bigrams are hash-salted per process (M10): order them from the tokens.
            features[idx] = (
                tokens,
                pairs,
                set(tokenize(chunk.title)),
                set(tokenize(chunk.section)),
            )
        self._features = features  # kept for M26: an extend updates this dict, not a rebuild
        self._reranker.attach_features(features)
        self.mask = WindowMask(self._chunks, self._tokens)
        # M22: the gate reads these caches; re-tokenising the winner was 71% of query CPU.
        self.confidence = Confidence(
            idf=self._sparse.idf,
            matrix=self._matrix,
            embedder=self._embedder,
            index_of=self._index_of,
            tokens=self._tokens,
            pairs=self._pairs,
            settings=settings,
        )

    @property
    def vocabulary(self) -> frozenset[str]:
        """Every term this tenant's corpus carries, across all revisions."""
        return self.mask.vocabulary

    def allowed(self, as_of: str) -> Allowed:
        """Indices in force on `as_of` and not deleted; None means every slot (FR-29, M39).

        The live set is applied here, beside the date filter, so every retriever and the gate
        filter a tombstone in one place instead of each keeping its own copy of the dead set.
        """
        allowed = self.mask.allowed(as_of)
        if self._live is None:
            return allowed
        return self._live if allowed is None else allowed & self._live

    def vocabulary_for(self, as_of: str) -> frozenset[str]:
        """Vocabulary of the revisions in force, so novelty is judged against that date."""
        return self.mask.vocabulary_for(as_of)

    def expander(self) -> TermExpander:
        """PMI table over this view's chunks (M27), built on first use; off by default."""
        if self._expander is None:
            self._expander = TermExpander(self._tokens)
        return self._expander

    def embed_query(self, query: str, *, timings: dict[str, float] | None = None) -> np.ndarray:
        """The query vector, computed once per request so the gate need not re-embed it."""
        return self.confidence.embed_query(query, timings=timings)

    def search(
        self,
        query: str,
        *,
        k: int,
        mode: str,
        depth: int | None = None,
        allowed: Allowed = None,
        query_vec: np.ndarray | None = None,
        timings: dict[str, float] | None = None,
    ) -> list[Passage]:
        s = self._settings
        depth = s.fusion_depth if depth is None else depth
        if mode == "sparse":
            started = start()
            ranked = self._sparse.search(tokenize(query), k=k, allowed=allowed)[:k]
            stamp(timings, "bm25_ms", started)
            return to_passages(self._chunks, ranked)
        if mode == "dense":
            dense = self._dense_search(
                query, k=k, allowed=allowed, query_vec=query_vec, timings=timings
            )
            return to_passages(self._chunks, dense[:k])
        candidates, context = self.candidate_set(
            query, depth=depth, allowed=allowed, query_vec=query_vec, timings=timings
        )
        started = start()
        reranked = self._reranker.rerank(
            query, candidates, k=min(k, s.rerank_candidates), context=context
        )
        stamp(timings, "rank_ms", started)
        return to_passages(self._chunks, reranked)

    def candidate_set(
        self,
        query: str,
        *,
        depth: int | None = None,
        allowed: Allowed = None,
        query_vec: np.ndarray | None = None,
        timings: dict[str, float] | None = None,
    ) -> tuple[list[tuple[int, float, str, str, str]], dict[str, dict[int, float]]]:
        """Fused candidates and their score context; `depth` truncates, `allowed` filters (M21)."""
        s = self._settings
        started = start()
        sparse_pool = self._sparse.search(tokenize(query), k=s.sparse_candidates, allowed=allowed)
        stamp(timings, "bm25_ms", started)
        dense_pool = self._dense_search(
            query, k=s.dense_candidates, allowed=allowed, query_vec=query_vec, timings=timings
        )
        if depth:
            sparse_pool, dense_pool = sparse_pool[:depth], dense_pool[:depth]
        started = start()
        lists = [[idx for idx, _ in sparse_pool], [idx for idx, _ in dense_pool]]
        fused = rrf(lists, k=s.rrf_k, weights=(s.rrf_weight_sparse, s.rrf_weight_dense))
        fused_top = sorted(fused.items(), key=lambda item: (-item[1], item[0]))
        candidates: list[tuple[int, float, str, str, str]] = []
        for idx, score in fused_top[: s.fused_candidates]:
            chunk = self._chunks[idx]
            candidates.append((idx, score, chunk.text, chunk.title, chunk.section))
        stamp(timings, "fuse_ms", started)
        return candidates, {"sparse": dict(sparse_pool), "cosine": dict(dense_pool)}

    @property
    def idf(self) -> dict[str, float]:
        """Corpus idf of this view; the trainer needs it to build the same features."""
        return self._sparse.idf

    def doc_of(self, idx: int) -> str:
        """Document id of a candidate index, for labelling training pairs (M8)."""
        return self._chunks[idx].doc_id

    def diagnose(
        self,
        query: str,
        passage: Passage,
        *,
        query_vec: np.ndarray | None = None,
        timings: dict[str, float] | None = None,
    ) -> dict[str, float]:
        """Confidence components of one retrieved passage, formulas from ATL-TDD-001 s.7."""
        return self.confidence.score(query, passage, query_vec=query_vec, timings=timings)

    def _dense_search(
        self,
        query: str,
        *,
        k: int,
        allowed: Allowed = None,
        query_vec: np.ndarray | None = None,
        timings: dict[str, float] | None = None,
    ) -> list[tuple[int, float]]:
        """Cosine via the prebuilt unit-norm matrix; zero-score chunks are not candidates."""
        if query_vec is None:
            query_vec = self.embed_query(query, timings=timings)
        started = start()
        # M40/L23: the rows may be blocks shared with the view this one grew from
        scores = dense_scores(self._matrix, query_vec)
        candidates = [
            (idx, score)
            for idx, score in enumerate(scores)
            if score > 0.0 and (allowed is None or idx in allowed)
        ]
        ranked = sorted(candidates, key=lambda item: (-item[1], item[0]))[:k]
        stamp(timings, "dense_ms", started)
        return ranked
