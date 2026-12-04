"""The noise floor (M34): how large a p95 difference this machine can resolve.

Every comparison in `results/` is one run of each arm, and two of them have already been taken
back: the writer/pre-grown split did not reproduce in `results/soak-interleaved-cow.md`, and a
second session shed 219 of 5,000 requests where the canonical run shed none. Those are not bad
luck, they are the size of the thing being measured. This script measures that size directly:
the *same* arm, repeated, with the same server, the same clients and the same corpus, so that
everything that moves between the repeats is the host, not the code.

Two intervals are reported, because they answer different questions and only one of them is
safe to quote:

* a bootstrap over the requests inside a run - the sampling error of a p95 estimated from
  ~500,000 autocorrelated samples. It comes out in hundredths of a millisecond, which is
  precisely why it is misleading: it says nothing about whether the run would read the same
  tomorrow, and the request series is not independent draws.
* the spread across the repeats - the reproducibility interval. This is the one a comparison
  between two arms has to clear, and its width sets the smallest difference the protocol can
  call.

The floor is stated as a minimum detectable effect for k runs per arm, at 95% significance and
at 80% power, so a future session can be planned instead of guessed: `--repeats` runs of
`--seconds` long, and a difference below the printed number is not a finding.

Run:  python -m bench.noise --repeats 5 --seconds 300     # -> results/noise-floor.*
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from bench.sweep import boot, build_database, run_load  # noqa: E402
from eval.run_eval import RESULTS, load_questions, provenance  # noqa: E402

SUBSAMPLE = 100_000  # requests per bootstrap replicate; more cannot move a p95
RESAMPLES = 1_000

# Student-t quantiles, two-sided 95% and one-sided 80%, by degrees of freedom. Hand-tabulated
# because scipy is not a dependency and never will be for four constants.
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
        8: 2.306, 9: 2.262, 10: 2.228, 12: 2.179, 14: 2.145, 16: 2.120, 20: 2.086}
T80 = {1: 1.376, 2: 1.061, 3: 0.978, 4: 0.941, 5: 0.920, 6: 0.906, 7: 0.896,
       8: 0.889, 9: 0.883, 10: 0.879, 12: 0.873, 14: 0.868, 16: 0.865, 20: 0.860}


def _t(table: dict[int, float], df: int) -> float:
    return table.get(df, table[max(table)])


def bootstrap_p95(values: list[float], *, seed: int) -> tuple[float, float, float]:
    """Sampling interval for one run's p95, by resampling its own requests.

    A fixed subsample is drawn first so the resamples stay cheap: at 100,000 draws the interval
    is already narrower than a tenth of a millisecond, i.e. far below anything the repeats show.
    """
    sample = np.asarray(values, dtype=float)
    rng = np.random.default_rng(seed)
    if len(sample) > SUBSAMPLE:
        sample = rng.choice(sample, SUBSAMPLE, replace=False)
    size = len(sample)
    draws = [float(np.percentile(sample[rng.integers(0, size, size)], 95.0))
             for _ in range(RESAMPLES)]
    draws.sort()
    return (statistics.fmean(draws), draws[int(0.025 * RESAMPLES)],
            draws[int(0.975 * RESAMPLES) - 1])


def bootstrap_session(values: list[float], *, seed: int = 7) -> tuple[float, float, float]:
    """Reproducibility interval: resample the k per-run p95s, report the median and its 95% band.

    Crude at k=5 and said to be crude in the report - it is a statement about these five
    sessions, not a population of sessions this machine will ever have.
    """
    rng = np.random.default_rng(seed)
    sample = np.asarray(values, dtype=float)
    draws = sorted(float(np.median(rng.choice(sample, len(sample), replace=True)))
                   for _ in range(RESAMPLES))
    return (statistics.median(values), draws[int(0.025 * RESAMPLES)],
            draws[int(0.975 * RESAMPLES) - 1])


def resolve(sd: float, k: int) -> tuple[float, float]:
    """Smallest p95 difference k runs per arm can call: at 95% significance, and at 80% power."""
    df = 2 * k - 2
    standard_error = sd * math.sqrt(2.0 / k)
    return _t(T975, df) * standard_error, (_t(T975, df) + _t(T80, df)) * standard_error


def _yes(called: bool) -> str:
    return "**yes**" if called else "no"


def _protocol(*, repeats: int, seconds: float, users: int) -> dict:
    """The protocol a run set answers, as every report records it."""
    return {"repeats": repeats, "seconds": seconds, "users": users,
            "arm": "control", "cache": "off", "think_ms": 0}


def _host_line(header: dict) -> str:
    """The machine that measured the set, so a second host's report does not read as this one's."""
    bits = [header.get("host"), header.get("cpu")]
    if header.get("cores"):
        bits.append(f"{header['cores']} cores")
    if header.get("ram_gb"):
        bits.append(f"{header['ram_gb']} GB RAM")
    known = [bit for bit in bits if bit]
    return "Host: " + " · ".join(known) if known else ""


def _same_host(header: dict, other: dict | None) -> bool:
    """Whether two reports were measured on the same machine."""
    if not other:
        return False
    keys = ("host", "cpu", "cores", "ram_gb")
    if all(header.get(key) and other.get(key) for key in keys):
        return all(header[key] == other[key] for key in keys)
    return header.get("platform") == other.get("platform")


def _committed_short() -> dict | None:
    """The committed 300 s repeat set, the floor a report may compare with.

    Read from the tree rather than typed into the prose: these are this laptop's numbers, and a
    report measured on another host must not borrow them. None when the set is not in the tree.
    """
    path = RESULTS / "noise-floor.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _transfer(sd: float, seconds: float, short: dict | None, header: dict) -> str:
    """Why a 10-minute comparison is priced on its own numbers, and against which 300 s set."""
    if seconds < 600:
        return ("The 300 s floor does not transfer to a 10-minute comparison: at that length the "
                "committed nine arms spread differently (next section), so the longer protocol "
                "has to be priced on its own numbers.")
    if short is None:
        return ("This set's own numbers are the price of a 10-minute comparison, and the "
                "committed 300 s set is not in the tree: a second host needs its own 300 s "
                "repeat set before a floor can be quoted.")
    short_stats = short.get("stats", {})
    short_sd = short_stats.get("sd")
    if not short_sd or not _same_host(header, short.get("provenance")):
        host = short.get("provenance", {}).get("host", "another host")
        return ("This set's own numbers are the price of a 10-minute comparison. They are not "
                "compared with the committed 300 s floor: that set was measured on "
                f"{host}, not this one, and a floor is a property of its host. A second host "
                "needs its own 300 s repeat set before the two can be compared.")
    short_runs = short_stats.get("runs", 5)
    floor = resolve(short_sd, short_runs)[0]
    return (f"This set's own numbers are the price of a 10-minute comparison, and they are "
            f"{sd / short_sd:.0f}x the committed 300 s floor of {floor:.2f} ms on this host "
            f"(sd {short_sd:.2f} ms over {short_runs} runs): the longer the run, the more "
            "time the host has to move while it is being measured.")


def _shorter(seconds: float, sd: float, measured_sd: float | None,
             long_stem: str | None, short: dict | None, header: dict) -> str:
    """Which duration has the finer floor, the report that measures 600 s, and by how much."""
    if seconds >= 600:
        short_sd = (short or {}).get("stats", {}).get("sd")
        if not short_sd or not _same_host(header, (short or {}).get("provenance")):
            return ("The committed 300 s floor was measured on another host, so it does not "
                    "transfer to this one: a second host has to repeat the 300 s set before "
                    "the two floors can be compared.")
        short_runs = short["stats"].get("runs", 5)
        committed = resolve(short_sd, short_runs)[0]
        own = resolve(sd, 3)[0]
        relation = "finer" if committed < own else "wider"
        return (f"The 300 s protocol is measured in `results/noise-floor.md` at "
                f"**{committed:.2f} ms** for {short_runs} runs, against this set's "
                f"**{own:.2f} ms**: it is the {relation} floor of the two, because a quiet "
                "five-minute run has less time to move.")
    if long_stem is None or measured_sd is None:
        return ("No 600 s repeat set is in the tree, so the only floor here is this report's "
                "own: the longer protocol has to be measured before its floor can be quoted.")
    longer = resolve(measured_sd, 3)[0]
    own = resolve(sd, 3)[0]
    relation = "wider" if longer >= own else "narrower"
    why = ("because the longer run gives the host more time to move while it is measured."
           if relation == "wider" else
           "so that set ran with the host quiet, and a floor measured that way is a property of "
           "the session rather than of the protocol.")
    return (f"The 600 s protocol is measured in `results/{long_stem}.md`, at **{longer:.2f} ms** "
            f"for three runs against this set's **{own:.2f} ms**: it is the {relation} floor of "
            f"the two, {why}")


def _daily(gap: float) -> str:
    """Whether this set's own repeats already crossed a session break."""
    if gap <= 120.0:
        return ("- **Day-to-day drift.** These repeats share one session, one boot, one power "
                "state. The second-session report (`results/bench-second-session.md`) moved a "
                "10-user p95 from 18.19 to 17.35 ms and shed 4.4% at 50 users where the "
                "canonical run shed nothing. Treat this as a lower bound on the noise.")
    return (f"- **Day-to-day drift.** This set already crosses one: {gap / 60:.1f} h idle "
            "between two of its repeats, so its sd contains a session break and is the wider "
            "floor. The second-session report (`results/bench-second-session.md`) moved a 10-user "
            "p95 from 18.19 to 17.35 ms and shed 4.4% at 50 users where the canonical run shed "
            "nothing. A floor that does not cross a break is a lower bound on the noise, not the "
            "noise itself.")


def _measured_reference(seconds: float, k: int, sd: float,
                        long_run: dict | None) -> tuple[float | None, int]:
    """The sd and run count of the 600 s set, for a report rendered at a finer duration."""
    if seconds >= 600:
        return sd, k
    if long_run is None:
        return None, 0
    return long_run["stats"]["sd"], long_run["stats"]["runs"]


def _measured_table(rows: list[dict], measured_sd: float | None) -> list[str]:
    """The committed comparisons against the floor they had, and against 600 s.

    A measured floor that cannot price these pairs gets no column of its own, only the prose the
    withdrawal section already writes: a column beside "separates?" would read as the floor the
    verdicts were made on, and that is the one thing an incompatible protocol's numbers are not.
    """
    if measured_sd is None:
        return [
            "| comparison | delta | floor (3 runs) | separates? |",
            "|---|---|---|---|",
        ] + [
            f"| {row['comparison']} | {row['delta']:+.2f} ms | {row['mde']:.2f} ms | "
            f"{_yes(row['separates'])} |"
            for row in rows
        ]
    return [
        "| comparison | delta | floor, as committed | floor, 3 repeats at 600 s | "
        "separates on the measured floor? |",
        "|---|---|---|---|---|",
    ] + [
        f"| {row['comparison']} | {row['delta']:+.2f} ms | {row['mde']:.2f} ms | "
        f"{row['mde_measured']:.2f} ms | "
        f"{_yes(row['separates_measured'])} |"
        for row in rows
    ]


def _measured_note(rows: list[dict], pooled: float, measured_sd: float | None,
                   tail: list[float], tail_sd: float, gap: float) -> list[str]:
    """How the 600 s spread and the committed one differ; empty at 600 s."""
    if measured_sd is None:
        return []
    mde_measured = resolve(measured_sd, 3)[0]
    if measured_sd < pooled:
        return [
            "",
            f"**The two spreads are different quantities.** The 600 s set prices a 3-run "
            f"comparison at **{mde_measured:.2f} ms** (sd {measured_sd:.2f} ms); the committed "
            f"nine arms price it at **{rows[0]['mde']:.2f} ms** (pooled sd {pooled:.2f} ms), "
            f"{pooled / measured_sd:.1f}x wider. That is not the same protocol: the 600 s set "
            "ran the same arm back to back inside the hour, while each of the nine was rotated "
            "through a session that also ran the other two, so its rounds sat minutes apart. A "
            "floor measured on back-to-back repeats cannot price a rotated comparison - it would "
            f"call a difference of {mde_measured:.2f} ms that the arms' own {pooled:.2f} ms "
            f"spread cannot support - so **{rows[0]['mde']:.2f} ms** stays the floor for these "
            f"pairs, and {mde_measured:.2f} ms is the floor for a set run back to back.",
        ]
    note = [
        "",
        f"**The two spreads are different quantities.** The 600 s set prices a 3-run "
        f"comparison at **{mde_measured:.2f} ms** (sd {measured_sd:.2f} ms); the committed "
        f"nine arms price it at **{rows[0]['mde']:.2f} ms** (pooled sd {pooled:.2f} ms), "
        f"{measured_sd / pooled:.1f}x wider.",
    ]
    if measured_sd >= pooled and len(tail) == 3 and gap > 120.0:
        note += [
            f"Nearly all of that gap is the {gap / 60:.1f} h the host sat idle before the "
            f"set's first repeat: its last three, run back to back, spread "
            f"{max(tail) - min(tail):.2f} ms (sd {tail_sd:.2f}) and would call "
            f"{resolve(tail_sd, 3)[0]:.2f} ms. So the committed {pooled:.2f} ms sits between "
            f"the two - {pooled / tail_sd:.1f}x the settled tail and well under this set's own "
            f"{measured_sd:.2f} ms - which is the answer this floor was built to give: a "
            "spread of a few milliseconds across three rounds is not run-to-run noise, it is "
            "the session moving, and rotating three rounds does not remove all of it. A "
            "10-minute comparison should be planned on the wider number, and a pair that "
            "clears one floor and not the other is a question, not a finding.",
        ]
    elif measured_sd >= pooled:
        note += [
            "The set that measured it crossed a session break, so it is the wider floor of "
            "the two, and this report's own numbers above are the finer one. Both are real: "
            "what separates them is how long the host has to move while it is being measured, "
            "which is why a 10-minute comparison is planned on the wider number.",
        ]
    return note


def _pair(comparison: str) -> str:
    return comparison.split(" (")[0]


def _withdrawal(rows: list[dict]) -> list[str]:
    """Whether the dropped split lost a real effect, decided by each pair against each floor."""
    floor = rows[0]["mde"]
    smallest = min(rows, key=lambda row: abs(row["delta"]))
    largest = max(rows, key=lambda row: abs(row["delta"]))
    called = [f"{_pair(row['comparison'])} {row['delta']:+.2f} ms"
              for row in rows if row["separates"]]
    measured = [f"{_pair(row['comparison'])} {row['delta']:+.2f} ms"
                for row in rows if row.get("separates_measured")]
    if called:
        lines = [
            "**The withdrawal is no longer supported.** " + "; ".join(called)
            + f" against an {floor:.2f} ms floor: what was dropped as unresolvable is a "
            "difference this protocol can call.",
        ]
    else:
        lines = [
            "**The withdrawal holds on the floor it was made on.** The smallest pair, "
            f"{_pair(smallest['comparison'])}, is {smallest['delta']:+.2f} ms against an "
            f"{floor:.2f} ms floor; the largest, {_pair(largest['comparison'])}, is "
            f"{largest['delta']:+.2f} ms, still under it. The report that dropped the split "
            "did not lose a real effect - it declined to call a difference its protocol could "
            "not resolve, and the arithmetic now says so out loud.",
        ]
    if "mde_measured" not in rows[0]:
        return lines
    mfloor = rows[0]["mde_measured"]
    if not rows[0]["measured_applies"]:
        lines += [
            f"The measured floor is **{mfloor:.2f} ms**, and it does not price these pairs: it "
            "was measured on back-to-back repeats, while the arms were rotated through a session "
            "that ran the other two, so the split stays dropped on their own floor.",
        ]
    elif measured:
        lines += [
            f"On the measured floor it reads differently: {len(measured)} of the {len(rows)} "
            f"pairs clear **{mfloor:.2f} ms** ({'; '.join(measured)}), so the dropped split "
            "is a difference the floor it was made on could not resolve and the measured one "
            "can - a question rather than a settled no-effect.",
        ]
    else:
        lines += [
            f"The measured floor is **{mfloor:.2f} ms**, and no pair clears it either, so the "
            "withdrawal holds on both.",
        ]
    return lines


def _committed_runs(stem: str, arm: str) -> list[dict]:
    rows = []
    for path in sorted(RESULTS.glob(f"soak-{arm}-{stem}-r*.json")):
        rows.append(json.loads(path.read_text(encoding="utf-8"))["row"])
    return rows


def _arm_stats(rows: list[dict]) -> dict:
    p95 = [row["p95_ms"] for row in rows]
    return {
        "runs": len(p95),
        "p95": p95,
        "median": round(statistics.median(p95), 3),
        "sd": round(statistics.stdev(p95), 3) if len(p95) > 1 else 0.0,
        "min": min(p95),
        "max": max(p95),
    }


def _summarise(runs: list[dict]) -> dict:
    """The set-level numbers of a finished repeat set, from its per-run rows."""
    p95 = [run["p95_ms"] for run in runs]
    median, low, high = bootstrap_session(p95)
    return {
        "runs": len(runs),
        "median": round(median, 3),
        "sd": round(statistics.stdev(p95), 3) if len(p95) > 1 else 0.0,
        "min": min(p95),
        "max": max(p95),
        "range": round(max(p95) - min(p95), 3),
        "session_ci": [round(low, 3), round(high, 3)],
        "rps": [run["rps"] for run in runs],
    }


def measure(*, repeats: int, seconds: float, users: int,
            partial: Path | None = None) -> tuple[list[dict], dict]:
    """The same arm `repeats` times: fresh database, fresh process, same load.

    Each finished run is checkpointed to `partial` before the next one starts, so a run cut short
    resumes where it stopped instead of spending its repeats again; every run carries its own
    start and finish time, and the report says so when the set it renders was not continuous.
    """
    answerable, _ = load_questions()
    questions = [row["query"] for row in answerable]
    runs: list[dict] = []
    if partial is not None and partial.exists():
        kept = json.loads(partial.read_text(encoding="utf-8"))["protocol"]
        if (kept["repeats"], kept["seconds"], kept["users"]) != (repeats, seconds, users):
            raise SystemExit(f"{partial.name}: checkpointed under {kept}, not this run")
        runs = json.loads(partial.read_text(encoding="utf-8"))["runs"]
        print(f"  resuming: {len(runs)} of {repeats} runs kept from {partial.name}",
              file=sys.stderr)
    for number in range(len(runs), repeats):
        started = datetime.now().isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "noise.db"
            build_database(db)
            server, port, state = boot(db)
            try:
                row = run_load(f"http://127.0.0.1:{port}", questions, users=users,
                               seconds=seconds, return_values=True)
            finally:
                server.shutdown()
                server.server_close()
                state.close()
        values = row.pop("values")
        mean, low, high = bootstrap_p95(values, seed=number)
        runs.append({
            **{key: row[key] for key in
               ("requests", "served", "shed", "failures", "p50_ms", "p95_ms", "p99_ms", "rps")},
            "samples": len(values),
            "bootstrap": [round(low, 3), round(mean, 3), round(high, 3)],
            "started": started,
            "finished": datetime.now().isoformat(timespec="seconds"),
        })
        print(f"  run {number + 1}/{repeats}: p95 {row['p95_ms']:.2f} ms, p50 {row['p50_ms']:.2f}, "
              f"{row['rps']:.1f} rps, {len(values)} answered, "
              f"bootstrap [{low:.2f}, {high:.2f}]", file=sys.stderr)
        if partial is not None:
            partial.parent.mkdir(parents=True, exist_ok=True)
            partial.write_text(json.dumps({
                "protocol": {"repeats": repeats, "seconds": seconds, "users": users},
                "runs": runs,
            }, indent=2), encoding="utf-8")
    return runs, _summarise(runs)


# Whichever 600 s repeat set exists prices a finer report; the continuous one is preferred
# because the mixed set crossed a 27.4 h session break before its first repeat.
MEASURED_STEMS = ("noise-floor-600-continuous", "noise-floor-600")


def _measured_long() -> tuple[dict | None, str | None]:
    """The 600 s repeat set that prices a finer report, and the stem its report lives under."""
    for stem in MEASURED_STEMS:
        path = RESULTS / f"{stem}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8")), stem
    return None, None


def comparison_table(measured_sd: float | None = None) -> list[dict]:
    """The three committed arms, tested against the floor their own protocol had."""
    arms = {arm: _arm_stats(_committed_runs("interleaved-cow", arm))
            for arm in ("control", "writer", "pregrown")}
    # Pooled within-arm spread of the nine 10-minute runs, the floor for a 3-run comparison.
    pooled = math.sqrt(statistics.fmean([arms[arm]["sd"] ** 2 for arm in arms]))
    mde3, _ = resolve(pooled, 3)
    rows = []
    for first, second in (("control", "writer"), ("control", "pregrown"), ("writer", "pregrown")):
        delta = arms[second]["median"] - arms[first]["median"]
        row = {
            "comparison": f"{second} - {first} (10 min, 3 rounds each)",
            "delta": round(delta, 2),
            "mde": round(mde3, 2),
            "separates": abs(delta) > mde3,
            "source": "results/soak-interleaved-cow.md",
        }
        if measured_sd is not None:
            mde_measured = resolve(measured_sd, 3)[0]
            row["mde_measured"] = round(mde_measured, 2)
            row["separates_measured"] = abs(delta) > mde_measured
            # A floor measured on back-to-back repeats can only price a rotated comparison if it
            # is at least as wide as the arms' own spread; a tighter one is another protocol's.
            row["measured_applies"] = measured_sd >= pooled
        rows.append(row)
    return rows


def _gap_minutes(runs: list[dict]) -> float:
    """Longest idle stretch between one run finishing and the next starting, in minutes."""
    gaps = []
    for previous, following in zip(runs, runs[1:], strict=False):
        if "finished" not in previous or "started" not in following:
            return 0.0
        gaps.append((datetime.fromisoformat(following["started"])
                     - datetime.fromisoformat(previous["finished"])).total_seconds())
    return max(gaps, default=0.0) / 60.0


def _continuity(runs: list[dict]) -> list[str]:
    """Says so when the repeats were resumed rather than run back to back."""
    if any("started" not in run for run in runs):
        return []
    gap = _gap_minutes(runs)
    if gap <= 2.0:
        return []
    span = f"{gap / 60:.1f} h" if gap > 120 else f"{gap:.0f} min"
    return [
        "",
        f"The set was not continuous: the longest idle between two runs was **{span}** "
        "(a resumed set), so that pair also spans whatever the host did while nothing was "
        "loading it. A break can only widen the spread, so the floor below is if anything "
        "conservative, and it is the same session-to-session movement L19 warns about.",
    ]


def write_report(runs: list[dict], stats: dict, *, protocol: dict,
                 stem: str = "noise-floor", measured_provenance: dict | None = None) -> None:
    # A report rendered from a run set keeps that set's provenance and protocol: re-rendering
    # must not claim this commit measured runs it did not, or call a 600 s set a 300 s one
    # because a CLI default said so.
    header = measured_provenance or provenance()
    k = len(runs)
    seconds = float(protocol["seconds"])
    users = int(protocol["users"])
    short = _committed_short()
    sd = stats["sd"]
    mde1, power1 = resolve(sd, max(k, 2))
    widths = [run["bootstrap"][2] - run["bootstrap"][0] for run in runs]
    width = statistics.fmean(widths)
    first, last = runs[0], runs[-1]
    drift = (last["p95_ms"] - first["p95_ms"]) / max(k - 1, 1)
    throughput_drop = (last["rps"] - first["rps"]) / first["rps"] * 100.0
    ordered = [run["p95_ms"] for run in runs]
    rises = all(second >= one for one, second in zip(ordered, ordered[1:], strict=False))
    falls = all(second <= one for one, second in zip(ordered, ordered[1:], strict=False))
    if rises:
        verdict = (
            "That is the host warming or throttling under its own steady load, and it is why an "
            "unrepeated A-then-B comparison is biased - the second arm is always the later one - "
            "and why the interleaved report rotates the order of its arms "
            "(`results/soak-interleaved-cow.md`): rotation turns a one-directional drift into "
            "noise the round spread already covers."
        )
    elif falls:
        verdict = (
            "That is the host settling rather than drifting: whatever else it was doing when the "
            "set opened had finished by the last run, and the first repeat is the one that paid "
            "for it. It is the same hazard from the other side - an unrepeated A-then-B "
            "comparison is biased toward whichever arm ran later, whichever way the session is "
            "moving - which is why `results/soak-interleaved-cow.md` rotates the order of its "
            "arms rather than trusting a sequence."
        )
    else:
        verdict = (
            "The runs do not move in one direction, so the spread is not a trend a rotation could "
            "cancel: it is the host's own state changing between runs, and no ordering of two "
            "arms would have been safe."
        )
    ratio = stats["range"] / width if width else 0.0
    if ratio >= 1.2:
        compare = (
            f"The repeats' spread ({stats['range']:.2f} ms) is {ratio:.1f}x that width, so "
            "quoting the bootstrap would understate the noise by that factor."
        )
    else:
        compare = (
            f"The repeats' spread ({stats['range']:.2f} ms) is no wider than that: a short run's "
            "interval is wide because it has few requests, not because it is honest about "
            "drift. Neither interval is a floor at this length - the floor below uses the "
            f"spread, and with only {k} runs it is a rough estimate in its own right."
        )
    gap = _gap_minutes(runs)
    tail = ordered[-3:]
    tail_sd = statistics.stdev(tail) if len(tail) > 1 else 0.0
    tail_note = [] if len(tail) < 3 or gap <= 120.0 else [
        "",
        f"The last three repeats, run back to back once the host had settled, spanned "
        f"**{max(tail) - min(tail):.2f} ms** ({min(tail):.2f}-{max(tail):.2f} ms, sd "
        f"**{tail_sd:.2f} ms**). That is the tail of the set, not the set: the spread above is "
        "what letting the host idle before the first repeat adds to it. Three settled repeats at "
        f"{seconds:.0f} s can call **{resolve(tail_sd, 3)[0]:.2f} ms**, so a p95 difference "
        "of a few "
        "milliseconds between two arms measured that way is not run-to-run noise - it is the "
        "session, and the set above is the honest price of ignoring that.",
    ]
    host_line = _host_line(header)
    transfer = _transfer(sd, seconds, short, header)
    lines = [
        "# The noise floor (M34): the same soak, repeated, and the difference it can call",
        "",
        f"Command: `python -m bench.noise --repeats {k} --seconds {seconds:.0f} --users {users}"
        + ("" if stem == "noise-floor" else f" --out {stem}")
        + f"` · commit `{header['commit']}`",
        *([host_line] if host_line else []),
        "",
        "The same arm, run repeatedly: control, 10 users, no think time (the saturation model), a "
        "fresh database and a fresh server process per run, and the same 24 frozen questions "
        "across the clients. Nothing varies between the runs except the host and its scheduler, "
        "so whatever spread appears is the spread a comparison between two *different* arms has "
        "to clear before it is a finding.",
        "",
        "## The repeats",
        "",
        "| run | requests | p50 ms | p95 ms | p99 ms | rps | 95% bootstrap CI for that run's p95 |",
        "|---|---|---|---|---|---|---|",
        *[
            f"| {number + 1} | {run['requests']} | {run['p50_ms']:.2f} | {run['p95_ms']:.2f} | "
            f"{run['p99_ms']:.2f} | {run['rps']:.1f} | "
            f"[{run['bootstrap'][0]:.2f}, {run['bootstrap'][2]:.2f}] |"
            for number, run in enumerate(runs)
        ],
        f"| **median** | | | **{stats['median']:.2f}** | | "
        f"{statistics.median(stats['rps']):.1f} | |",
        "",
        f"Across the {k} runs the p95 reads **{stats['median']:.2f} ms** (median), "
        f"**sd {sd:.2f} ms**, range **{stats['min']:.2f}-{stats['max']:.2f} ms** "
        f"({stats['range']:.2f} ms wide), and a bootstrap over the {k} run values puts the "
        f"median at **[{stats['session_ci'][0]:.2f}, {stats['session_ci'][1]:.2f}] ms**. Every run "
        "answered "
        "every request it sent: "
        f"{min(run['failures'] for run in runs)} failures and "
        f"{sum(run['shed'] for run in runs)} shed across the set. With k={k} a percentile band "
        "over the run values can only return observed values, so that interval reads as the "
        "min-max range: it is crude, and it is labelled crude rather than dressed up.",
        *_continuity(runs),
        "",
        "## Drift across the set",
        "",
        f"The repeats were not interchangeable draws. p95 {'rose' if drift > 0 else 'fell'} from "
        f"**{first['p95_ms']:.2f} ms** to **{last['p95_ms']:.2f} ms** across the {k} runs "
        f"(**{drift:+.2f} ms per run**, {'monotone' if rises or falls else 'not monotone'}) while "
        f"throughput {'fell' if throughput_drop < 0 else 'rose'} from **{first['rps']:.1f} to "
        f"{last['rps']:.1f} rps** (**{throughput_drop:+.1f}%**). {verdict} The sd above therefore "
        "averages a trend rather than describing independent noise, and it is a floor, not a "
        "guarantee.",
        *tail_note,
        "",
        "## Two intervals, and only one of them is worth quoting",
        "",
        f"The per-run bootstrap intervals above average **{width:.2f} ms** wide. That is the "
        "sampling error of a p95 estimated from hundreds of thousands of requests, and it is the "
        "wrong interval for every question this project asks: it assumes the requests are "
        "independent draws from one distribution, while in a "
        f"{seconds:.0f}-second run the host drifts, a background process wakes up, and a hundred "
        f"thousand requests in a row share the same slow patch. {compare}",
        "",
        "What a comparison needs is the reproducibility spread, and the floor below is built from "
        "it.",
        "",
        "## The floor",
        "",
        f"With sd {sd:.2f} ms at {seconds:.0f} s per run, a two-arm comparison at k runs per arm "
        "reaches 95% significance when the difference exceeds `t(0.975, 2k-2) * sd * sqrt(2/k)`:",
        "",
        "| k runs per arm | called significant | 80% power |",
        "|---|---|---|",
        *[
            f"| {runs_per_arm} | **{resolve(sd, runs_per_arm)[0]:.2f} ms** | "
            f"{resolve(sd, runs_per_arm)[1]:.2f} ms |"
            for runs_per_arm in (3, 5, 7, 10, 14)
        ],
        "",
        f"At this session's own k={k} the floor is **{mde1:.2f} ms** for a difference called "
        f"significant, and **{power1:.2f} ms** for one the protocol would find 4 times in 5. A "
        f"delta below that is not evidence; it is the host. {transfer}",
        "",
        "The same arithmetic applied to the nine committed 10-minute runs (three rounds per arm) "
        "is in the table below, because that is the protocol the existing reports used.",
        "",
    ]
    long_run, long_stem = (None, None) if seconds >= 600 else _measured_long()
    measured_sd, measured_runs = _measured_reference(seconds, k, sd, long_run)
    mde_measured = None if measured_sd is None else resolve(measured_sd, 3)[0]
    rows = comparison_table(measured_sd)
    arms = {arm: _arm_stats(_committed_runs("interleaved-cow", arm))
            for arm in ("control", "writer", "pregrown")}
    pooled = math.sqrt(statistics.fmean([arms[arm]["sd"] ** 2 for arm in arms]))
    prices = measured_sd is not None and rows[0].get("measured_applies", False)
    table = _measured_table(rows, measured_sd if prices else None)
    daily = _daily(gap)
    shorter = _shorter(seconds, sd, measured_sd, long_stem, short, header)
    measured_note = _measured_note(rows, pooled, measured_sd, tail, tail_sd, gap)
    lines += [
        "## Which of the committed comparisons actually separate",
        "",
        f"The nine 10-minute arms (`results/soak-interleaved-cow.md`) have a pooled within-arm sd "
        f"of **{pooled:.2f} ms** over their three rounds each at 600 s, so a 3-run comparison on "
        f"this machine can call a difference of **{rows[0]['mde']:.2f} ms** and no smaller.",
        "",
        *table,
        "",
        *_withdrawal(rows),
        *measured_note,
        "",
        "Reading the other committed comparisons against the same standard:",
        "",
        "| comparison | difference | source | verdict |",
        "|---|---|---|---|",
        "| naive vs shipped index, mean | 2.21x (2.0-2.9x across invocations) | "
        "`results/perf-m22.md` | **separates** - the ratio is an order of magnitude above the "
        "floor, "
        "and its own range is already the honest way to quote it |",
        "| incremental append vs rebuild, 10k chunks | 575 ms vs 11,311 ms (19.7x) | "
        "`results/scale.md` | **separates** - the append moved 575-1,469 ms between sessions, and "
        "even the worst of it is 8x under the rebuild |",
        "| cache hit vs cache off, p50 | 1.64 vs 2.39 ms | `results/cache.md` | **not on this "
        "floor** - a 240-request sequential harness, not a 10-user soak; the report already "
        "declines the p95 for the same reason |",
        "| reload check before vs after M30 | 3,031 vs 1,793 ms over 600 checks | L23 | **not on "
        "this floor** - exact counters from one run, not a latency distribution; the per-request "
        "p50s (3.45 vs 1.46 ms) are a share of that total, and the comparison rests on the "
        "counts |",
        "| holding a copy vs the matrix alone, 10k chunks | 39.5 vs 39.3 MB | "
        "`results/memory.md` | "
        "**a magnitude claim, not a difference test** - the two agree to 0.2 MB, which is what "
        "\"the copy is the matrix\" asserts, and the report says the remainder is below what "
        "those readings resolve |",
        "",
        "## What this floor does not cover",
        "",
        daily,
        "- **Other machines and operating systems.** L13 and L19 already say the absolute numbers "
        "do not transfer; the floor does not either.",
        f"- **A different duration.** The floor is stated for {seconds:.0f} s per run. A shorter "
        "run has fewer requests to average drift over; a longer one has more time for the slow "
        "drift to act. " + shorter,
        "- **Any comparison whose two arms differ in more than the code** - a different corpus, a "
        "different load model or a different machine needs its own repeat set.",
        "",
    ]
    payload = {
        "provenance": header,
        "protocol": {"arm": "control", "cache": "off", "think_ms": 0, **protocol,
                     "repeats": k},
        "runs": runs,
        "stats": {**stats, "bootstrap_width": round(width, 3), "range_over_width": round(ratio, 2)},
        "mde": {f"k{runs_per_arm}": [round(resolve(sd, runs_per_arm)[0], 3),
                                    round(resolve(sd, runs_per_arm)[1], 3)]
                for runs_per_arm in (3, 5, 7, 10, 14)},
        "measured_long": None if measured_sd is None else {
            "sd": round(measured_sd, 3), "runs": measured_runs,
            "mde3": None if mde_measured is None else round(mde_measured, 3),
        },
        "committed": {"pooled_sd": round(pooled, 3), "mde3": rows[0]["mde"], "rows": rows},
    }
    (RESULTS / f"{stem}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (RESULTS / f"{stem}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written: results/{stem}.md")


def main() -> int:
    parser = argparse.ArgumentParser(description="repeat one soak arm and measure the floor")
    parser.add_argument(
        "--repeats", type=int, default=None,
        help="runs to measure (default 5); a rendered run set keeps its own",
    )
    parser.add_argument(
        "--seconds", type=float, default=None,
        help="seconds per run (default 300); a rendered run set keeps its own",
    )
    parser.add_argument(
        "--users", type=int, default=None,
        help="client processes (default 10); a rendered run set keeps its own",
    )
    parser.add_argument(
        "--out",
        default="noise-floor",
        help="report stem; a longer run is a different question and gets its own name",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="keep the runs already checkpointed for this stem instead of starting over",
    )
    parser.add_argument(
        "--from-json",
        help="render the report from a checkpointed run set instead of measuring a new one",
    )
    args = parser.parse_args()
    if args.from_json:
        payload = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        # The report takes the protocol of the run set it renders, not this invocation's
        # defaults; an explicit flag that disagrees names a different question, so it is refused.
        protocol = _protocol(repeats=len(payload["runs"]),
                             seconds=float(payload["protocol"]["seconds"]),
                             users=int(payload["protocol"]["users"]))
        for name, given, kept in (("--seconds", args.seconds, protocol["seconds"]),
                                  ("--users", args.users, protocol["users"]),
                                  ("--repeats", args.repeats, protocol["repeats"])):
            if given is not None and given != kept:
                raise SystemExit(
                    f"{args.from_json}: checkpointed at {kept}, not {given} ({name})")
        write_report(payload["runs"], _summarise(payload["runs"]), protocol=protocol,
                     stem=args.out, measured_provenance=payload.get("provenance"))
        return 0
    repeats = 5 if args.repeats is None else args.repeats
    seconds = 300.0 if args.seconds is None else args.seconds
    users = 10 if args.users is None else args.users
    partial = RESULTS / f"{args.out}.partial.json" if args.resume else None
    runs, stats = measure(repeats=repeats, seconds=seconds, users=users, partial=partial)
    write_report(runs, stats, protocol=_protocol(repeats=repeats, seconds=seconds,
                                                users=users), stem=args.out)
    if partial is not None and partial.exists():
        partial.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
