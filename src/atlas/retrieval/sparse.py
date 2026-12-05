"""Sparse retrieval: BM25 over an inverted index (ATL-TDD-001 s.3).

Query cost is proportional to the postings of the query's terms, not to the
corpus; ties are broken by chunk index so equal scores order deterministically.
"""

from __future__ import annotations

import math

from ..config import SETTINGS, Settings
from ..text.tokenize import tokenize


class BM25Index:
    """Built once per tenant view; queried many times."""

    def __init__(self, chunk_texts: list[str], *, settings: Settings = SETTINGS) -> None:
        self._settings = settings
        token_docs = [tokenize(text) for text in chunk_texts]
        self._doc_len = [len(tokens) for tokens in token_docs]
        self._avgdl = sum(self._doc_len) / len(self._doc_len) if self._doc_len else 0.0
        self.idf: dict[str, float] = {}
        self._postings: dict[str, list[tuple[int, int]]] = {}
        for idx, tokens in enumerate(token_docs):
            for term, tf in _term_counts(tokens).items():
                self._postings.setdefault(term, []).append((idx, tf))
        n_docs = len(self._doc_len)
        for term, postings in self._postings.items():
            self.idf[term] = math.log((n_docs + 1) / (len(postings) + 0.5))

    @classmethod
    def grown(cls, previous: BM25Index, chunk_texts: list[str]) -> BM25Index:
        """A new index holding `previous` plus new chunks, keeping every posting built (M26, M32).

        The sweep over `idf` is O(vocabulary), not O(chunks): idf is a function of document
        frequency and corpus size, both of which just moved, so every term's weight shifts a
        little and has to be recomputed. That is cheap next to re-tokenising the corpus, and
        it is the reason an ingest no longer costs the same as a cold start.

        M32 copies instead of appending, because M31's checker thread did this while requests
        were reading: `idf.clear()` then `update()` had a window in which `self.idf[term]`
        raised KeyError, and `_doc_len` grew under a scoring loop that used it as an index.
        The copy goes to the containers an append would touch - the doc lengths, the postings
        dict, and only the posting lists of the terms the new chunks use. The new idf dict is
        handed to the new view's embedder and rankers; `previous` keeps its own.
        """
        token_docs = [tokenize(text) for text in chunk_texts]
        grown = cls.__new__(cls)
        grown._settings = previous._settings
        start = len(previous._doc_len)
        grown._doc_len = previous._doc_len + [len(tokens) for tokens in token_docs]
        grown._avgdl = sum(grown._doc_len) / len(grown._doc_len) if grown._doc_len else 0.0
        postings = dict(previous._postings)
        for offset, tokens in enumerate(token_docs):
            for term, tf in _term_counts(tokens).items():
                postings[term] = postings.get(term, []) + [(start + offset, tf)]
        grown._postings = postings
        n_docs = len(grown._doc_len)
        grown.idf = {
            term: math.log((n_docs + 1) / (len(rows) + 0.5)) for term, rows in postings.items()
        }
        return grown

    @classmethod
    def pruned(cls, previous: BM25Index, removed_texts: list[str]) -> BM25Index:
        """A new index that has forgotten `removed_texts`, keeping every posting (M39).

        The removed chunks keep their slots, and a query already filters them through the
        index's live set, so the postings and the doc-length list are shared untouched. What
        has to move is idf: document frequency drops by one for every removed chunk that
        carried the term, and the corpus size and mean length drop with those chunks. That is
        O(removed tokens) plus the same O(vocabulary) sweep an append pays, not O(corpus).

        A term whose only chunks were removed keeps an empty live frequency; its postings are
        never scored, because every one of them is tombstoned. The removed length is taken
        from the text rather than from a frozenset, so `avgdl` stays exact.
        """
        token_docs = [tokenize(text) for text in removed_texts]
        pruned = cls.__new__(cls)
        pruned._settings = previous._settings
        pruned._doc_len = previous._doc_len  # positions are shared: postings index them
        pruned._postings = previous._postings
        live = len(previous._doc_len) - len(token_docs)
        length = sum(previous._doc_len) - sum(len(tokens) for tokens in token_docs)
        pruned._avgdl = (length / live) if live > 0 else 0.0
        frequencies = {term: len(rows) for term, rows in previous._postings.items()}
        for tokens in token_docs:
            for term in _term_counts(tokens):
                frequencies[term] = frequencies.get(term, 0) - 1
        pruned.idf = {
            term: math.log((live + 1) / (count + 0.5))
            for term, count in frequencies.items()
        }
        return pruned

    @classmethod
    def reingested(
        cls, previous: BM25Index, removed_texts: list[str], new_texts: list[str]
    ) -> BM25Index:
        """A new index with `removed_texts` forgotten and `new_texts` appended (M43).

        This is `pruned` and `grown` in one step, because a re-ingest at an unchanged
        effective date does both: the chunk id stays and its text changes, so the old row
        is tombstoned and a new row is appended in its place. The postings of the removed
        text stay, exactly as a deletion's do, and the appended rows get their own slots;
        what moves is every document frequency (down for the removed chunks, up for the
        new ones), the corpus size and the mean length. That is O(removed tokens + new
        tokens) plus the same O(vocabulary) idf sweep an append pays, not O(corpus).
        """
        token_docs = [tokenize(text) for text in new_texts]
        reingested = cls.__new__(cls)
        reingested._settings = previous._settings
        start = len(previous._doc_len)
        reingested._doc_len = previous._doc_len + [len(tokens) for tokens in token_docs]
        postings = dict(previous._postings)
        for offset, tokens in enumerate(token_docs):
            for term, tf in _term_counts(tokens).items():
                postings[term] = postings.get(term, []) + [(start + offset, tf)]
        reingested._postings = postings
        removed_docs = [tokenize(text) for text in removed_texts]
        frequencies = {term: len(rows) for term, rows in postings.items()}
        for tokens in removed_docs:
            for term in _term_counts(tokens):
                frequencies[term] = frequencies.get(term, 0) - 1
        live = len(previous._doc_len) + len(token_docs) - len(removed_docs)
        length = sum(reingested._doc_len) - sum(len(tokens) for tokens in removed_docs)
        reingested._avgdl = (length / live) if live > 0 else 0.0
        reingested.idf = {
            term: math.log((live + 1) / (count + 0.5))
            for term, count in frequencies.items()
        }
        return reingested

    def search(
        self, query_terms: list[str], *, k: int, allowed: frozenset[int] | None = None
    ) -> list[tuple[int, float]]:
        """Top-k (chunk_index, score), score desc, ties by ascending chunk index (FR-09, FR-12).

        `allowed` (M21) restricts scoring to chunks in force on a date, so a superseded
        revision cannot occupy a slot that a later filter would then have to remove.
        """
        scores: dict[int, float] = {}
        for term, _qtf in _term_counts(query_terms).items():
            postings = self._postings.get(term)
            if not postings:
                continue
            idf = self.idf[term]
            k1, b, avgdl = self._settings.bm25_k1, self._settings.bm25_b, self._avgdl
            for idx, tf in postings:
                if allowed is not None and idx not in allowed:
                    continue
                denom = tf + k1 * (1 - b + b * self._doc_len[idx] / avgdl)
                scores[idx] = scores.get(idx, 0.0) + idf * (tf * (k1 + 1)) / denom
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return ranked[:k]


def _term_counts(tokens: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1
    return counts
