"""Every `results/...` path a document cites is a file that git tracks.

The evidence index, the limitations register and the plan all point a reader at the report behind a
number. A citation naming a file nobody committed is a broken promise the rest of the suite cannot
see: the report is on someone's disk, the docs read as if it were in the tree, and the number loses
its provenance for everyone who clones. This happens by accident rather than by decision — an arm
run writes `results/soak-x-r3.md` and the commit that adds it uses a pathspec that quietly misses
the summary those runs feed.

So the rule is mechanical: resolve every citation, expand the brace and glob forms, and require each
resolution to appear in `git ls-files results/`. A file that exists but is untracked fails the same
assertion a missing file does, because to a reader of the repository they are the same thing.

Templates are not citations: `results/perf-<phase>.md` names a shape, so a token carrying `<` is
skipped. Globs are citations of every file they match, so each match must be tracked.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"

CITE = re.compile(r"results/[A-Za-z0-9_./{}<>*,-]+")
BRACE = re.compile(r"\{([^}]*)\}")


def _documents() -> list[Path]:
    return [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]


def _tracked() -> set[str]:
    done = subprocess.run(
        ["git", "ls-files", "-z", "--", "results"],
        cwd=ROOT,
        capture_output=True,
    )
    if done.returncode != 0:
        pytest.skip("not a git checkout: `git ls-files` cannot answer")
    names = done.stdout.decode("utf-8", "replace").split("\0")
    return {name.replace("\\", "/") for name in names if name}


def _citations(text: str) -> list[str]:
    """Each cited path, with a `{md,json}` brace form expanded into its parts."""
    found = []
    for match in CITE.finditer(text):
        raw = match.group(0).rstrip(".,;:`)\"'")
        if not raw or raw.endswith("/") or "<" in raw:
            continue
        brace = BRACE.search(raw)
        if brace and not any(char in brace.group(1) for char in "*?"):
            parts = brace.group(1).split(",")
            found += [raw[: brace.start()] + part + raw[brace.end() :] for part in parts]
        else:
            found.append(raw)
    return found


def _resolved(cited: str) -> list[str]:
    """The files a citation names: itself, or every match when it carries a glob."""
    return sorted(path.relative_to(ROOT).as_posix() for path in ROOT.glob(cited) if path.is_file())


def _problems() -> list[str]:
    tracked = _tracked()
    out = []
    for doc in _documents():
        for cited in _citations(doc.read_text(encoding="utf-8")):
            hits = _resolved(cited)
            where = doc.relative_to(ROOT).as_posix()
            if not hits:
                out.append(f"{where}: {cited} is not on disk")
            else:
                out += [
                    f"{where}: {hit} exists but is not tracked"
                    for hit in hits
                    if hit not in tracked
                ]
    return out


def test_cited_results_paths_are_tracked():
    problems = _problems()
    assert not problems, (
        "documents cite `results/` files that are missing or uncommitted:\n  "
        + "\n  ".join(problems)
        + "\nCommit the report, or point the citation at the file that shipped."
    )


def test_the_scan_sees_the_documents():
    """A regex that matches nothing would pass the test above while checking nothing."""
    docs = _documents()
    assert len(docs) >= 30, f"only {len(docs)} documents found; the docs tree moved"
    total = sum(len(_citations(path.read_text(encoding="utf-8"))) for path in docs)
    assert total >= 100, f"only {total} citations parsed; the citation pattern is wrong"
