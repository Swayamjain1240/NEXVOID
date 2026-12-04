"""The answer path (FR-13..FR-19, FR-29, FR-30): gate, extract, cite, or refuse.

The MVP generator is deliberately extractive: every sentence in the answer is taken
verbatim from the top passage, so "answer contains only sourced text" (FR-13) holds by
construction, and citation accuracy is 1.0 because the only citation IS the passage the
text came from (FR-14, FR-15). Refusal is a deliberate `Answer` with `refused=True` and no
citations (FR-16), never an exception: an empty tenant is "no documents", which the gate
refuses safely. FR-19: an empty or stopword-only query is an InputError (HTTP 400 upstream).

M21: `as_of` answers against the revisions in force on that date (FR-29); a rule only a later
revision carries is refused with that date (FR-30). M27 edits the retrieval query only.
"""

from __future__ import annotations

import os
import time
import uuid

from .breaker import CircuitBreaker, CircuitOpen
from .config import SETTINGS, Settings
from .expand import query_for_retrieval
from .fsm import Flow, State
from .guard import scan
from .interfaces import Answer, Citation, DependencyError, InputError, Passage
from .retrieval import HybridIndex
from .select import select
from .support import novelty, refuses, unseen_terms
from .text.tokenize import tokenize
from .versions import effective_from, later_revision, parse_as_of

# One breaker per process: generation is a shared dependency, not a per-request one.
_GENERATOR_BREAKER = CircuitBreaker(threshold=SETTINGS.breaker_threshold)


def answer_query(
    index: HybridIndex,
    query: str,
    *,
    tenant_id: str,
    settings: Settings = SETTINGS,
    mode: str = "hybrid",
    as_of: str = "",
) -> Answer:
    """One question in, one cited extractive answer or a refusal out (FR-13..FR-17, FR-29)."""
    trace_id = uuid.uuid4().hex[:16]
    total_start = time.perf_counter()
    if not tokenize(query):
        raise InputError("empty or stopword-only query")  # FR-19, maps to 400
    as_of = parse_as_of(as_of)  # a bad date is a 400, never a quiet reinterpretation
    flow = Flow()  # stage 2: the states this request walks, recorded as it walks them
    verdict = scan(query)  # NFR-10: refuse injection-shaped input before retrieval
    if verdict.blocked:
        flow.to(State.BLOCKED)  # never RETRIEVE: the index is not touched below
        return Answer(
            query=query,
            text="",
            citations=(),
            confidence=0.0,
            refused=True,
            mode="blocked",
            degraded=False,
            refusal_reason="blocked",
            timings_ms={
                "retrieve_ms": 0.0,
                "gate_ms": _ms(time.perf_counter() - total_start),
                "extract_ms": 0.0,
                "total_ms": _ms(time.perf_counter() - total_start),
                "retrieval": {},
            },
            trace_id=trace_id,
            as_of=as_of,
            flow=flow.trail(),
        )

    stages: dict[str, float] = {}  # M22: sub-stages, written into this request's dict
    flow.to(State.RETRIEVE)
    retrieve_start = time.perf_counter()
    retrieval_query = query_for_retrieval(query, index, tenant_id, settings)  # M27
    report = index.diagnostics(
        retrieval_query, tenant_id=tenant_id, mode=mode, as_of=as_of, timings=stages
    )
    retrieve_ms = (time.perf_counter() - retrieve_start) * 1000.0
    flow.to(State.ASSESS)
    gate_start = time.perf_counter()

    unseen: tuple[str, ...] = ()
    refusal_reason = ""
    if report is not None:
        passage, parts = report
        confidence = round(parts["confidence"], 4)
        # theta follows the embedder's score scale (settings.theta), never a global
        gate_passes = confidence >= settings.theta
        if not gate_passes:
            refusal_reason = "low_confidence"
        else:
            # Second, independent signal (M14): confidence asks "does this passage match?",
            # this asks "does the corpus contain these words at all?". Scoped to the revisions
            # in force (M21), so a word introduced in 2026 cannot make a 2024 answer look known.
            view = index.view(tenant_id)
            vocabulary = view.vocabulary_for(as_of) if view is not None else frozenset()
            unseen = unseen_terms(query, vocabulary)
            if refuses(
                confidence=confidence,
                theta=settings.theta,
                novel=novelty(query, vocabulary),
                unseen=len(unseen),
                floor=settings.refusal_novelty_floor,
            ):
                gate_passes = False
                refusal_reason = "unknown_terms"
    else:
        passage, confidence, gate_passes = None, 0.0, False
        refusal_reason = "low_confidence"

    not_yet = ""
    if not gate_passes and as_of:
        # FR-30: the evidence exists, it just did not exist *yet* on the date asked about. The
        # check runs the same retrieval with no date filter and asks what would have won.
        not_yet = later_revision(
            index.diagnostics(retrieval_query, tenant_id=tenant_id, mode=mode),
            as_of=as_of,
            theta=settings.theta,
        )
        if not_yet:
            refusal_reason = "not_yet_in_effect"
    gate_ms = (time.perf_counter() - gate_start) * 1000.0
    timings: dict[str, float | dict[str, float]] = {
        "retrieve_ms": _ms(retrieve_ms),
        "gate_ms": _ms(gate_ms),
        "extract_ms": 0.0,
        "total_ms": _ms((time.perf_counter() - total_start) * 1000.0),
        "retrieval": {key: _ms(value) for key, value in stages.items()},
    }
    if not gate_passes:
        flow.to(State.REFUSED)  # a refusal after the gate read the corpus; a block did not
        return Answer(  # refusal is deliberate, never an exception (FR-16, FR-17, FR-30)
            query=query,
            text="",
            citations=(),
            confidence=confidence,
            refused=True,
            mode=mode,
            degraded=False,
            timings_ms=timings,
            trace_id=trace_id,
            refusal_reason=refusal_reason,
            unseen=unseen,
            as_of=as_of,
            effective_from=effective_from(not_yet) if not_yet else "",
            flow=flow.trail(),
        )

    flow.to(State.EXTRACT)
    extract_start = time.perf_counter()
    degraded = False
    try:
        text = _GENERATOR_BREAKER.call(
            lambda: _extract(query, passage, max_sentences=settings.max_answer_sentences)
        )
    except (CircuitOpen, DependencyError, TimeoutError):
        # NFR-16 degraded mode: generation failed or was skipped, so answer from the
        # retrieved passage verbatim and SAY SO (degraded=True). The breaker's job is to
        # stop paying the failure twice: after the threshold, the call is not attempted
        # at all, which is the difference between a degraded answer and a slow one.
        text = passage.text[: settings.citation_snippet_chars]
        degraded = True
    timings["extract_ms"] = _ms((time.perf_counter() - extract_start) * 1000.0)
    timings["total_ms"] = _ms((time.perf_counter() - total_start) * 1000.0)
    flow.to(State.ANSWERED)
    citations = (
        Citation(
            chunk_id=passage.chunk_id,
            doc_id=passage.doc_id,
            title=passage.title,
            section=passage.section,
            snippet=text[: settings.citation_snippet_chars],
            valid_from=passage.valid_from,
            valid_to=passage.valid_to,
        ),
    )
    return Answer(
        query=query,
        text=text,
        citations=citations,
        confidence=confidence,
        refused=False,
        mode=mode,
        degraded=degraded,
        timings_ms=timings,
        trace_id=trace_id,
        as_of=as_of,
        flow=flow.trail(),
    )


def _extract(query: str, passage: Passage, *, max_sentences: int) -> str:
    """The generator; selection lives in `select.py` (FR-13, FR-18) and `_failing()` is the
    fault injection the degraded path is measured with."""
    if _failing():
        raise DependencyError("simulated generator failure")
    return select(query, passage, max_sentences=max_sentences)


def _ms(seconds: float) -> float:
    return round(seconds, 3)


def _failing() -> bool:
    """Fault injection for the degraded-mode evidence (ATLAS_FAULT=generator)."""
    return os.environ.get("ATLAS_FAULT", "") == "generator"
