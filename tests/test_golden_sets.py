"""Every labelled question set keeps the shape the harness reads (M38).

The sets are frozen data, so a malformed row is not a bug the code will catch: a question whose
`relevant_doc_ids` names a document that does not exist scores every retriever as a miss, and an
unanswerable row carrying a document id makes a refusal look like a failure. Both are silent.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SETS = sorted((ROOT / "eval").glob("golden_set*.jsonl"))
DOCS = {path.stem for path in (ROOT / "corpus" / "campus").glob("*.md")}


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_there_is_more_than_one_set():
    assert len(SETS) >= 7  # v1..v7: the evaluated sets and the appended ones


@pytest.mark.parametrize("path", SETS, ids=lambda path: path.stem)
def test_a_labelled_set_keeps_its_shape(path):
    rows = _rows(path)
    assert rows, f"{path.name} is empty"
    ids = [row["id"] for row in rows]
    assert len(ids) == len(set(ids)), f"{path.name} repeats an id"
    for row in rows:
        assert isinstance(row["query"], str) and row["query"].strip()
        docs = row.get("relevant_doc_ids")
        if row.get("answerable", True) is False:
            assert docs == [], f"{row['id']} is unanswerable but cites a doc"
            continue
        if docs is None:
            # a temporal row that refuses by date: the asked date has no evidence, by design
            assert "expect_effective" in row, f"{row['id']} has no evidence and no date"
            continue
        assert docs, f"{row['id']} is answerable with no evidence"
        assert set(docs) <= DOCS, f"{row['id']} names a document that does not exist"
