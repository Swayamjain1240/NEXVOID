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

import functools
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"

CITE = re.compile(r"results/[A-Za-z0-9_./{}<>*,-]+")
BRACE = re.compile(r"\{([^}]*)\}")


def _documents() -> list[Path]:
    """Both READMEs, because README-HR is the page a reviewer reads first."""
    return [
        ROOT / "README.md",
        ROOT / "README-HR.md",
        *sorted((ROOT / "docs").rglob("*.md")),
    ]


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
    scanned = {path.relative_to(ROOT).as_posix() for path in docs}
    assert {"README.md", "README-HR.md"} <= scanned, "a README is not being scanned"
    total = sum(len(_citations(path.read_text(encoding="utf-8"))) for path in docs)
    assert total >= 100, f"only {total} citations parsed; the citation pattern is wrong"


# --- the counts a reader quotes back ---------------------------------------------------------
#
# A citation test proves the report is in the tree. It does not prove the sentence beside it still
# says the right number, and README-HR's counts are the ones a recruiter repeats. That page said
# "80 reports with provenance headers" while the tree held 81, and nothing failed. So every count
# it and README.md state is re-derived from the repository here. A claim that matches nothing
# fails too, so rewording a sentence cannot quietly stop the check.


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        pytest.skip(f"`git {' '.join(args)}` cannot answer here")
    return done.stdout


def _reports() -> int:
    """Committed markdown reports, which is what the READMEs count."""
    return sum(1 for name in _tracked() if name.endswith(".md"))


def _adrs() -> int:
    return sum(1 for name in _git("ls-files", "docs/adr").splitlines() if name.endswith(".md"))


def _design_docs() -> int:
    """`docs/*.md` at the top level: the numbered design documents, not ADRs or release notes."""
    names = [name for name in _git("ls-files", "docs").splitlines() if name.endswith(".md")]
    return sum(1 for name in names if name.count("/") == 1)


def _tags() -> int:
    return len(_git("tag").splitlines())


def _commits_at(sha: str) -> int:
    return int(_git("rev-list", "--count", sha).strip())


@functools.cache
def _collected_tests() -> int:
    """Ask the collector, so the count is the suite's own rather than a number copied by hand."""
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    found = re.search(r"(\d+) tests? collected", done.stdout)
    if not found:
        pytest.skip("the collector printed no count, so the test claim cannot be compared")
    return int(found.group(1))


def _same(fn):
    """A resolver that ignores the match, for the counts that depend on nothing in the sentence."""
    return lambda _match: fn()


CLAIMS: tuple[tuple[str, re.Pattern[str], object], ...] = (
    ("the report count", re.compile(r"(\d+) committed reports in `results/`"), _same(_reports)),
    ("the report count in the index row", re.compile(r"(\d+) reports with provenance"),
     _same(_reports)),
    ("the report count in the footer", re.compile(r"(\d+) committed measurement"),
     _same(_reports)),
    ("the test count", re.compile(r"(\d+) automated tests"), _same(_collected_tests)),
    ("the test count in the table", re.compile(r"\| Automated tests \| (\d+) \|"),
     _same(_collected_tests)),
    ("the test count beside make test", re.compile(r"# (\d+) tests"),
     _same(_collected_tests)),
    ("the test count in the footer", re.compile(r"(\d+) tests ·"), _same(_collected_tests)),
    ("the ADR count", re.compile(r"(\d+) architecture decision records"), _same(_adrs)),
    ("the ADR count in the index row", re.compile(r"(\d+) records with rejected"), _same(_adrs)),
    ("the design-document count", re.compile(r"(\d+) design documents"), _same(_design_docs)),
    ("the release-tag count", re.compile(r"(\d+) release tags"), _same(_tags)),
    (
        "the commit count",
        re.compile(r"(\d+) commits at `([0-9a-f]{7,40})`"),
        lambda match: _commits_at(match.group(2)),
    ),
)


def _readmes() -> list[Path]:
    """The two pages that describe the project as it is now. Ledgers and release notes quote the
    counts of the commit they record, so they are deliberately not checked here."""
    return [ROOT / "README.md", ROOT / "README-HR.md"]


def test_the_counts_in_the_readmes_are_the_counts_in_the_tree():
    problems = []
    for name, pattern, resolve in CLAIMS:
        seen = 0
        for doc in _readmes():
            where = doc.relative_to(ROOT).as_posix()
            for match in pattern.finditer(doc.read_text(encoding="utf-8")):
                seen += 1
                claimed = int(match.group(1))
                actual = resolve(match)
                if claimed != actual:
                    problems.append(f"{where}: {name} reads {claimed}, the tree says {actual}")
        if not seen:
            problems.append(f"no document states {name} any more; restore the claim or the check")
    assert not problems, "the READMEs disagree with the tree:\n  " + "\n  ".join(problems)
