"""M26/M39/M43: growing, revising, pruning and re-ingesting a view without rebuilding it.

The interesting failures are not "did the new chunk arrive" but "did the old ones survive":
a chunk whose text changed under the same id must not answer from the old row, and a view that
appends anyway would answer with text the store no longer holds. M39 patched a closed revision
window and a deletion; M43 patches the re-ingest that keeps the id and changes the text by
tombstoning the old row and appending the new one. The tests below hold every path to the
same standard: the old rows are still there, and a tombstoned slot is never scored.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time
import urllib.parse
import urllib.request

from atlas import cli
from atlas.config import SETTINGS
from atlas.refresher import Reloaders
from atlas.retrieval import HybridIndex
from atlas.retrieval.grow import grown_view
from atlas.server import ServerState, make_server
from atlas.store import Store
from tests.conftest import MINI_CORPUS

NEW_DOC = (
    "# Library Rules\n\n"
    "## Loans\n\n"
    "The library lends four books at a time for fourteen days. A loan can be renewed twice "
    "unless another reader has reserved the title. A lost book is charged at replacement cost.\n"
)
EXAM_DOC = (
    "# Examination Rules\n\n"
    "## Malpractice\n\n"
    "Copying in an examination is malpractice and leads to cancellation of the paper. The "
    "committee hears the case within thirty days of the invigilation report.\n"
)
REVISED_ATTENDANCE = (
    "# Attendance Policy\n\n"
    "## Condonation\n\n"
    "Students must keep eighty percent attendance for every course in a semester. Below the "
    "bar the student is detained and cannot sit the end-term examination.\n"
)


def _add(store, tmp_path, name, text, *, tenant="campus", effective=None, doc_id=None):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return store.upsert_document(
        tenant_id=tenant, path=path, effective=effective, doc_id=doc_id
    )


def test_an_ingested_document_is_appended_not_rebuilt(mini_store, tmp_path):
    index = HybridIndex(mini_store)
    before = index.search("library loans", tenant_id="campus", k=3)
    # hashed vectors collide, so "no match" is not an empty list: assert on the document
    assert all(passage.doc_id != "library-rules" for passage in before)
    built = index.view("campus")
    before = len(built._chunks)
    _add(mini_store, tmp_path, "library-rules.md", NEW_DOC)
    assert index.refresh("campus") == "extend"
    # M32: the growth is a new view. The one a request may be holding is left as it was, so
    # nothing was rebuilt *and* nothing was written to under a reader.
    assert index.view("campus") is not built
    assert len(built._chunks) == before
    assert "library-rules" not in built._index_of
    hits = index.search("library loans", tenant_id="campus", k=3)
    assert hits and hits[0].doc_id == "library-rules"


def test_a_growth_never_writes_to_the_view_a_request_holds(mini_store, tmp_path):
    """M32: the checker used to clear the idf dict and extend lists under a scoring loop.

    A request that grabbed the view before the ingest has to finish against a complete
    structure - that is why the growth copies and the index swaps, instead of extending.
    """
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)
    held = index.view("campus")
    chunks, tokens = list(held._chunks), len(held._tokens)
    idf = dict(held._sparse.idf)
    _add(mini_store, tmp_path, "library-rules.md", NEW_DOC)
    _add(mini_store, tmp_path, "exam-rules.md", EXAM_DOC)
    assert index.refresh("campus") == "extend"
    # the containers an append would have touched are the ones still holding their old rows
    assert held._chunks == chunks
    assert len(held._tokens) == tokens
    assert held._sparse.idf == idf  # the sweep landed on a copy, not on the held dict
    assert held.search("attendance for every course", k=1, mode="hybrid")
    grown = index.view("campus")
    assert grown is not held and len(grown._chunks) == len(chunks) + 2


def test_a_reingest_at_an_unchanged_date_is_patched(mini_store, tmp_path):
    """M43: same id, changed text - the old row is tombstoned and the new one appended."""
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)
    built = index.view("campus")
    chunks = list(built._chunks)
    _add(mini_store, tmp_path, "attendance-policy.md", REVISED_ATTENDANCE,
         doc_id="attendance-policy")
    assert index.refresh("campus") == "reingest"
    # the swap rule holds here too: the view a request already holds is untouched
    assert index.view("campus") is not built
    assert built._chunks == chunks
    grown = index.view("campus")
    assert len(grown._chunks) > len(chunks)
    assert grown._chunks[: len(chunks)] == chunks  # the old rows kept their slots
    # only the rows whose text changed are tombstoned; the untouched chunks stay live
    assert grown._removed
    assert len(grown._removed) < len(chunks)
    hits = index.search("attendance every course", tenant_id="campus", k=1)
    assert "eighty percent" in hits[0].text
    # the old text is never scored: it survives only as a tombstoned row
    all_hits = index.search("attendance every course", tenant_id="campus", k=10)
    assert all("seventy-five percent" not in passage.text for passage in all_hits)
    # and the patched view orders like a fresh build on this corpus, as the prune does
    fresh = HybridIndex(mini_store).search("attendance every course", tenant_id="campus", k=5)
    assert [passage.chunk_id for passage in all_hits[:5]] == [
        passage.chunk_id for passage in fresh
    ]


def test_a_closed_revision_window_is_applied_without_a_rebuild(mini_store, tmp_path):
    """M39: a window is a tuple, not a posting list, so the closed revision stays indexed."""
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)
    built = index.view("campus")
    chunks = len(built._chunks)
    _add(mini_store, tmp_path, "attendance-policy@2025-01-01.md", REVISED_ATTENDANCE,
         effective="2025-01-01", doc_id="attendance-policy")
    assert index.refresh("campus") == "revise"
    # a swap, and the old rows are still in the new view: nothing was dropped to patch it
    assert index.view("campus") is not built
    assert len(built._chunks) == chunks
    # both revisions answer as of their own date, which is the point of keeping the old rows
    new = index.search("attendance every course", tenant_id="campus", k=1, as_of="2025-01-01")
    assert "eighty percent" in new[0].text
    old = index.search("attendance every course", tenant_id="campus", k=1, as_of="2024-06-01")
    assert "seventy-five percent" in old[0].text


def test_a_deleted_document_is_pruned_without_a_rebuild(mini_store):
    """M39: a deletion is a tombstone plus an idf sweep, and it ranks like a fresh build."""
    index = HybridIndex(mini_store)
    index.search("grading", tenant_id="campus", k=3)
    built = index.view("campus")
    chunks = len(built._chunks)
    assert mini_store.delete_document(tenant_id="campus", doc_id="grading-system") > 0
    assert index.refresh("campus") == "prune"
    assert index.view("campus") is not built
    # the slot survives and no answer may cite it - but the view a request already held still
    # has its rows, which is why the delete is a tombstone and not an edit under a reader
    assert len(index.view("campus")._chunks) == chunks
    assert all(p.chunk_id for p in index.view("campus")._chunks)  # slots, not hole markers
    hits = index.search("grade points", tenant_id="campus", k=5)
    assert all(passage.doc_id != "grading-system" for passage in hits)
    held_hits = built.search("grade points", k=5, mode="hybrid")
    assert any(passage.doc_id == "grading-system" for passage in held_hits)
    # a tombstoned slot is never scored, so the pruned view orders like a build that never
    # held the document at all
    query = "attendance for every course"
    pruned = index.search(query, tenant_id="campus", k=5)
    fresh = HybridIndex(mini_store).search(query, tenant_id="campus", k=5)
    assert [passage.chunk_id for passage in pruned] == [passage.chunk_id for passage in fresh]


def test_compaction_reclaims_the_rows_a_deletion_left(mini_store):
    """M45: compaction is the rebuild that drops the tombstones, swapped in like a growth."""
    index = HybridIndex(mini_store)
    index.search("grading", tenant_id="campus", k=3)
    built = index.view("campus")
    chunks = list(built._chunks)
    assert mini_store.delete_document(tenant_id="campus", doc_id="grading-system") > 0
    assert index.refresh("campus") == "prune"
    held = index.view("campus")
    assert held._live is not None and len(held._chunks) > len(held._live)
    assert index.compact("campus") == "compacted"
    compacted = index.view("campus")
    # the swap rule, as every growth has it: a request holding the old view finishes
    assert compacted is not held
    assert built._chunks == chunks  # the held view was not written back to
    # every slot a compacted view holds is live: the tombstoned rows are gone
    assert len(compacted._chunks) < len(held._chunks)
    assert compacted._live is None
    assert compacted._removed == frozenset()
    assert all(passage.doc_id != "grading-system" for passage in
               index.search("grade points", tenant_id="campus", k=5))
    # nothing to build is "missing", like a check on a tenant with no view
    assert index.compact("nobody") == "missing"


def test_the_cli_deletes_a_document_without_a_rebuild(tmp_path, capsys):
    """M39: the tombstone is reachable from the shell, `atlas delete --tenant --doc`."""
    db = tmp_path / "atlas-cli.db"
    doc = tmp_path / "grading-system.md"
    doc.write_text(MINI_CORPUS["grading-system.md"], encoding="utf-8")
    assert cli.main(["--db", str(db), "ingest", str(doc), "--tenant", "campus"]) == 0
    capsys.readouterr()  # the ingest receipt is not what this test is about

    assert cli.main(["--db", str(db), "delete", "--tenant", "campus",
                     "--doc", "grading-system"]) == 0
    assert "deleted" in capsys.readouterr().out
    # a repeated delete is idempotent, like the store method it reaches
    assert cli.main(["--db", str(db), "delete", "--tenant", "campus",
                     "--doc", "grading-system"]) == 0
    assert "nothing deleted" in capsys.readouterr().out
    store = Store(db)
    try:
        assert store.stats(tenant_id="campus") == {"documents": 0, "chunks": 0}
    finally:
        store.close()


def test_a_shared_grow_keeps_the_old_rows_by_reference(mini_store, tmp_path):
    """M40/L23: the rows are blocks, so a grow copies no matrix and ranks the same."""
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)
    built = index.view("campus")
    matrix = built._matrix
    _add(mini_store, tmp_path, "library-rules.md", NEW_DOC)
    assert index.refresh("campus", shared=True) == "extend"
    grown = index.view("campus")
    added = len(grown._chunks) - len(built._chunks)
    assert len(grown._matrix.blocks) == 2
    assert grown._matrix.blocks[0] is matrix  # the rows already held were not copied
    assert grown._matrix.blocks[1].shape[0] == added
    # the block-wise scores order exactly like a copied matrix, from the same base view:
    # a fresh index now would embed the old rows on the new idf, which is L21, not L23
    query = "attendance for every course"
    new = [chunk for chunk in mini_store.list_chunks(tenant_id="campus")
           if chunk.chunk_id not in built._index_of]
    copied = grown_view(built, new)
    shared = grown_view(built, new, shared=True)
    assert [p.chunk_id for p in shared.search(query, k=5, mode="hybrid")] == [
        p.chunk_id for p in copied.search(query, k=5, mode="hybrid")
    ]
    # the gate reads a single row, so the shared rows have to answer there too
    shared_gate = shared.diagnose(query, shared.search(query, k=1, mode="hybrid")[0])
    copied_gate = copied.diagnose(query, copied.search(query, k=1, mode="hybrid")[0])
    assert abs(shared_gate["confidence"] - copied_gate["confidence"]) < 1e-9


def test_a_copied_grow_after_a_shared_one_still_makes_one_matrix(mini_store, tmp_path):
    """M40: the two kinds of grow mix, and only the copied one holds a matrix."""
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)
    _add(mini_store, tmp_path, "library-rules.md", NEW_DOC)
    index.refresh("campus", shared=True)
    _add(mini_store, tmp_path, "exam-rules.md", EXAM_DOC)
    assert index.refresh("campus") == "extend"
    grown = index.view("campus")
    assert not hasattr(grown._matrix, "blocks")
    assert grown._matrix.shape[0] == len(grown._chunks)
    hits = index.search("examination malpractice", tenant_id="campus", k=3)
    assert hits and hits[0].doc_id == "exam-rules"


class _Recorder:
    """Stands in for the index: records what a check asked the growth to do."""

    def __init__(self) -> None:
        self.seen: list[bool] = []

    def refresh(self, tenant_id: str, *, shared: bool = False) -> str:
        self.seen.append(shared)
        return "none"


def test_the_shared_grow_is_opt_in_and_the_checker_asks_for_it():
    """M42: the default is the copy, and the one switch flips it inside the serving process."""
    assert SETTINGS.shared_refresh is False
    assert dataclasses.replace(SETTINGS, shared_refresh=True).shared_refresh is True
    for shared, expected in ((True, True), (False, False)):
        recorder = _Recorder()
        settings = dataclasses.replace(SETTINGS, reload_ms=1.0, shared_refresh=shared)
        reloaders = Reloaders(recorder, settings)
        try:
            assert reloaders.touch("campus") is True
            deadline = time.monotonic() + 2.0
            while not recorder.seen:
                assert time.monotonic() < deadline, "the checker did not run in 2 s"
                time.sleep(0.005)
        finally:
            reloaders.stop()
        assert recorder.seen and recorder.seen[0] is expected


def test_refresh_is_a_no_op_when_nothing_was_ingested(mini_store):
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)
    assert index.refresh("campus") == "none"
    assert index.refresh("nobody") == "missing"


def test_incremental_growth_keeps_the_same_rankings(mini_store, tmp_path):
    """The idf drift of an append must not reorder a result; `results/scale.md` says why."""
    index = HybridIndex(mini_store)
    index.search("attendance", tenant_id="campus", k=1)  # build the view first
    _add(mini_store, tmp_path, "library-rules.md", NEW_DOC)
    _add(mini_store, tmp_path, "exam-rules.md", EXAM_DOC)
    assert index.refresh("campus") == "extend"
    query = "attendance for every course"
    grown = index.search(query, tenant_id="campus", k=5)
    fresh = HybridIndex(mini_store).search(query, tenant_id="campus", k=5)
    assert [passage.chunk_id for passage in grown] == [passage.chunk_id for passage in fresh]


def test_the_store_runs_in_wal_mode(tmp_path):
    store = Store(str(tmp_path / "wal.db"))
    try:
        assert store._conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        store.close()


def test_a_serving_process_picks_up_an_ingest(tmp_path):
    """The other process is modelled by a second connection to the same file (WAL)."""
    db = tmp_path / "reload.db"
    # gate and novelty floor opened: this test is about the reload path, not the refusal path
    settings = dataclasses.replace(
        SETTINGS,
        api_token="",
        confidence_theta=0.0,
        refusal_novelty_floor=0.0,
        reload_ms=1.0,
    )
    store = Store(str(db), settings=settings)
    for name, content in MINI_CORPUS.items():
        doc = tmp_path / name
        doc.write_text(content, encoding="utf-8")
        tenant = "other" if name == "hostel-rules.md" else "campus"
        store.upsert_document(tenant_id=tenant, path=doc)
    store.close()
    state = ServerState(str(db), settings=settings)
    server = make_server(("127.0.0.1", 0), state)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        before = _ask(base, "library loans")
        assert all(citation["doc_id"] != "library-rules" for citation in before["citations"])
        other = Store(str(db))
        try:
            doc = tmp_path / "library-rules.md"
            doc.write_text(NEW_DOC, encoding="utf-8")
            other.upsert_document(tenant_id="campus", path=doc)
        finally:
            other.close()
        # M31: the check is a thread, so the bound is "within one interval", not "by the next
        # request". Wait for the tick rather than assuming it has happened.
        deadline = time.monotonic() + 2.0
        answer = _ask(base, "library loans")
        while answer["citations"][0]["doc_id"] != "library-rules":
            assert time.monotonic() < deadline, "the checker did not pick the ingest up in 2 s"
            time.sleep(0.01)
            answer = _ask(base, "library loans")
        assert answer["refused"] is False
        assert answer["citations"][0]["doc_id"] == "library-rules"
        assert state.reload_stats()["outcomes"].get("extend") == 1
    finally:
        server.shutdown()
        server.server_close()
        state.store.close()


def _ask(base_url, query):
    url = f"{base_url}/v1/ask?q={urllib.parse.quote(query)}"
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read())


def test_the_corpus_version_moves_only_when_the_corpus_does(mini_store, tmp_path):
    """M30: the reload check reads a counter, so the counter has to move on any write.

    The triggers live in the schema rather than in `upsert_document`, which is the point: a
    second connection or the ingest CLI moves the counter too. What must not move it is a
    re-ingest of unchanged content, because that is the case the check exists to skip.
    """
    tenant = "campus"
    start = mini_store.corpus_version(tenant)
    assert start >= 1  # the fixture's 18 documents each moved it
    assert mini_store.corpus_version("campus-control") == 0  # per tenant, not global

    assert _add(mini_store, tmp_path, "library-rules.md", NEW_DOC) > 0
    added = mini_store.corpus_version(tenant)
    assert added > start

    assert _add(mini_store, tmp_path, "library-rules.md", NEW_DOC) == 0  # unchanged: no write
    assert mini_store.corpus_version(tenant) == added

    revised = NEW_DOC.replace("four books at a time", "three books at a time")
    _add(mini_store, tmp_path, "library-rules.md", revised)
    assert mini_store.corpus_version(tenant) > added


def test_no_request_pays_for_the_reload_check(mini_store, tmp_path):
    """M31: the check is on a per-tenant thread, so a request's cost does not include it.

    Under M26-M30 this test would fail by contradiction: the first request after the interval
    did the store round trip itself, so serving N requests for ten intervals meant N checks.
    """
    index = HybridIndex(mini_store)
    settings = dataclasses.replace(SETTINGS, reload_ms=1000.0)
    state = ServerState.__new__(ServerState)  # no server: the state is all the handler needs
    state.settings = settings
    state.store = mini_store
    state.index = index
    from atlas.admission import Admission
    from atlas.cache import AnswerCache
    from atlas.refresher import Reloaders

    state.admission = Admission(limit=4, queue_limit=4, wait_ms=1)
    state.cache = AnswerCache(0)
    state.reloaders = Reloaders(index, settings)

    try:
        index.view("campus")  # a view has to exist before a check can find a change
        for _ in range(20):
            state.reload("campus")  # what every request does: one dict lookup
        stats = state.reload_stats()
        assert stats["threads"] == 1
        assert stats["on_request_thread"] is False
        assert stats["count"] == 0  # nothing checked: the interval has not elapsed
        assert stats["interval_ms"] == 1000.0
    finally:
        state.close()
