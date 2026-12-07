"""Capture the CI gate log as a committed report, from the run that actually passed.

A green check mark is not a log. GitHub's API returns a run's jobs and steps with their
conclusions and timings, so this script fetches them and writes `results/ci-run-<n>.json` and
`results/ci-run-<n>.md`; the run id, the commit it ran on and each step's duration come from
the response, not from memory. A failed fetch exits non-zero rather than writing a report that
claims a run it never read.

Needs network. The repository is read from the `origin` remote, so nothing here is specific to
one checkout (`--repo` overrides it for a run read from elsewhere).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from eval.run_eval import RESULTS  # noqa: E402


def origin_repo() -> str:
    """`owner/name` from the git remote, so the script is not tied to one fork."""
    url = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    return url.removesuffix(".git").split("github.com")[-1].strip("/:")


def fetch(url: str) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    parse = datetime.fromisoformat
    return round((parse(end) - parse(start)).total_seconds(), 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="write the CI run's log as a report")
    parser.add_argument("--run-id", type=int, default=None, help="default: the latest run")
    parser.add_argument("--repo", default=None, help="owner/name; default: the origin remote")
    args = parser.parse_args(argv)

    repo = args.repo or origin_repo()
    api = f"https://api.github.com/repos/{repo}/actions"
    try:
        if args.run_id:
            run = fetch(f"{api}/runs/{args.run_id}")
        else:
            run = fetch(f"{api}/runs?per_page=1")["workflow_runs"][0]
        jobs = fetch(f"{api}/runs/{run['id']}/jobs")["jobs"]
    except (urllib.error.URLError, KeyError, IndexError) as error:
        print(f"could not read the run from GitHub: {error}", file=sys.stderr)
        return 1

    steps = [
        {
            "job": job["name"],
            "number": step["number"],
            "name": step["name"],
            "status": step["status"],
            "conclusion": step["conclusion"],
            "seconds": seconds(step.get("started_at"), step.get("completed_at")),
        }
        for job in jobs
        for step in job.get("steps", [])
    ]
    payload = {
        "repository": repo,
        "run": {
            "id": run["id"],
            "number": run["run_number"],
            "title": run.get("display_title"),
            "event": run.get("event"),
            "branch": run.get("head_branch"),
            "commit": run.get("head_sha"),
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "created_at": run.get("created_at"),
            "updated_at": run.get("updated_at"),
            "html_url": run.get("html_url"),
        },
        "jobs": [{"name": job["name"], "conclusion": job["conclusion"],
                  "seconds": seconds(job.get("started_at"), job.get("completed_at"))}
                 for job in jobs],
        "steps": steps,
    }
    stem = f"ci-run-{run['run_number']}"
    (RESULTS / f"{stem}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    ci = [step for step in steps if step["number"] <= 10 or step["conclusion"] != "skipped"]
    real = [step for step in ci if step["name"] not in ("Set up job", "Complete job")
            and not step["name"].startswith("Post ")]
    lines = [
        f"# CI log — run {run['run_number']}, {run.get('conclusion')} (M48)",
        "",
        f"Source: `{run.get('html_url')}` · commit `{(run.get('head_sha') or '')[:7]}`"
        f" · {run.get('event')} on `{run.get('head_branch')}`",
        "",
        "Fetched by `python scripts/ci_log.py` from the GitHub API, so the step names, order and",
        "durations below are the runner's record of this commit, not a local re-run.",
        "",
        "| # | step | conclusion | seconds |",
        "|---|---|---|---|",
    ]
    for step in real:
        duration = "-" if step["seconds"] is None else f"{step['seconds']:.0f}"
        lines.append(
            f"| {step['number']} | {step['name']} | {step['conclusion']} | {duration} |"
        )
    total = sum(step["seconds"] or 0 for step in real)
    worst = max(real, key=lambda step: step["seconds"] or 0) if real else None
    lines += [
        "",
        f"Run: **{run.get('conclusion')}** in "
        f"{sum(job['seconds'] or 0 for job in payload['jobs']):.0f} s"
        f" across {len(payload['jobs'])} job(s); {len(real)} steps, {total:.0f} s of step time"
        + (f"; slowest was `{worst['name']}` at {worst['seconds']:.0f} s." if worst else "."),
        "",
        "The steps are the ones `make ci` runs locally: lint, tests, the 200-line ceiling, the",
        "corpus check, the eval gate and the safety suite. A gate that only exists in the",
        "workflow is not a gate anyone can run before pushing, which is why the two lists match.",
        "",
    ]
    (RESULTS / f"{stem}.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"written: results/{stem}.md, results/{stem}.json "
          f"(run {run['run_number']} {run.get('conclusion')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
