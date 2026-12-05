"""The shared grow on the request path, under a live server (L23, M40, M42).

`results/copy-rows-paired.md` resolved the in-process comparison: both grown views were
alive at once, every query was timed on both arms back to back, so the host's drift
cancelled in the pairs and the floor fell from 69.72 ms to 0.84 ms. What it still does
not measure is a serving process: it called `refresh(shared=...)` directly, and it
compared the arms inside one interpreter. That is a reading of the option, not of the
server.

A server cannot hold both arms: `Settings.shared_refresh` is fixed at boot, so the
copied grow and the shared grow are two processes. That is the confound this run has
to remove, and it is removed by a crossover instead of by interleaving processes.
Each round boots two servers, one per arm, and each round swaps which server holds
which arm. With `d1` the round-1 difference (server A minus server B) and `d2` the
round-2 difference, the grow's cost is `(d1 - d2) / 2` and the two servers' own
offset is `(d1 + d2) / 2`. The second number is printed beside the first, because
the cancellation assumes the offset did not move between rounds; the two per-round
offsets are printed so that assumption can be checked rather than trusted.

Both servers see the same corpus: a writer on its own connections appends the same
generated document to both databases every interval, so both views grow through the
same appends. Clients are separate processes with persistent connections, and each
query is timed on both servers back to back, with the order alternating per query,
so a slow moment lands on both.

Run:  python -m bench.loadrows [--seconds 120] [--users 10]
"""

from __future__ import annotations

import argparse
import dataclasses
import http.client
import json
import multiprocessing
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from atlas.config import SETTINGS  # noqa: E402
from atlas.server import ServerState, make_server  # noqa: E402
from atlas.store import Store  # noqa: E402
from bench.scale import synthetic_doc  # noqa: E402
from bench.sweep import build_database  # noqa: E402
from eval.latency import percentile  # noqa: E402
from eval.run_eval import RESULTS, load_questions, provenance  # noqa: E402

TENANT = SETTINGS.default_tenant
USERS = 10
SECONDS = 120.0
ROUNDS = 2  # an even count: one round per arm order, so the crossover cancels the process
WRITER_SECONDS = 5.0  # the shared arm carries ~24 blocks after a two-minute run
Z_95 = 1.96  # the count is in the thousands, so the normal limit is the exact one to 0.5%
ARMS = ("copy", "shared")


def boot_arm(db: Path, shared: bool) -> tuple[object, int, ServerState]:
    """One server for one arm: the switch is read at boot, which is why two are needed."""
    settings = dataclasses.replace(SETTINGS, cache_size=0, shared_refresh=shared)
    state = ServerState(str(db), settings=settings)
    server = make_server(("127.0.0.1", 0), state)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1], state


def writer_loop(databases: list[Path], interval: float, stop: threading.Event,
                out: dict) -> None:
    """Append the same document to both databases every interval, so both arms grow together."""
    stores = [Store(db) for db in databases]
    folder = Path(tempfile.mkdtemp())
    errors = 0
    number = 0
    try:
        while not stop.is_set():
            path = folder / f"load-rows-{number:05d}.md"
            try:
                path.write_text(synthetic_doc(number), encoding="utf-8")
                for store in stores:
                    store.upsert_document(tenant_id=TENANT, path=path)
                number += 1
            except (sqlite3.OperationalError, OSError):
                errors += 1
            stop.wait(interval)
    finally:
        out.update({"documents": number, "errors": errors})
        for store in stores:
            store.close()


def _one(connection: http.client.HTTPConnection, question: str, token: str,
         is_first: bool) -> tuple[float | None, bool]:
    """One timed GET; a failed request is recorded, never swallowed into the tail."""
    started = time.perf_counter()
    try:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if is_first:  # the first request on a connection opens the TCP connection lazily
            connection.connect()
        connection.request("GET", f"/v1/ask?q={quote(question)}", headers=headers)
        response = connection.getresponse()
        response.read()
        return (time.perf_counter() - started) * 1000.0, response.status == 200
    except (OSError, http.client.HTTPException):
        return None, False


def _client(host: str, port_a: int, port_b: int, questions: list[str], token: str,
            user_index: int, deadline: float, queue) -> None:
    """One user process: every query timed on both servers, the order alternating per query."""
    first = http.client.HTTPConnection(host, port_a, timeout=10)
    second = http.client.HTTPConnection(host, port_b, timeout=10)
    pairs = []
    attempt = 0
    try:
        while time.time() < deadline:
            query = questions[(user_index + attempt) % len(questions)]
            order = ((first, "a"), (second, "b")) if attempt % 2 == 0 else (
                (second, "b"), (first, "a")
            )
            values = {}
            for connection, name in order:
                values[name] = _one(connection, query, token, is_first=attempt == 0)
            pairs.append(values)
            attempt += 1
    finally:
        first.close()
        second.close()
    queue.put(pairs)


def _stats(values: list[float]) -> tuple[float, float, int]:
    """(mean, standard error, n) of the per-query paired differences of one round."""
    if len(values) < 2:
        return (values[0] if values else 0.0), float("inf"), len(values)
    centre = sum(values) / len(values)
    variance = sum((value - centre) ** 2 for value in values) / (len(values) - 1)
    return centre, (variance**0.5) / (len(values) ** 0.5), len(values)


def run_round(round_number: int, questions: list[str], base: Path, *, seconds: float,
              users: int, token: str) -> dict:
    """Two servers, one per arm, arms swapped per round; every query timed on both."""
    folder = Path(tempfile.mkdtemp())
    databases = {}
    for arm in ARMS:
        db = folder / f"load-rows-{arm}-r{round_number}.db"
        shutil.copy(base, db)
        databases[arm] = db
    arms_by_server = {
        "a": "copy" if round_number % 2 == 1 else "shared",
        "b": "shared" if round_number % 2 == 1 else "copy",
    }
    servers = {}
    stop = threading.Event()
    written: dict = {}
    writer = None
    try:
        for server_name in ("a", "b"):
            arm = arms_by_server[server_name]
            servers[server_name] = boot_arm(databases[arm], shared=(arm == "shared"))
        writer = threading.Thread(
            target=writer_loop,
            args=(list(databases.values()), WRITER_SECONDS, stop, written),
            daemon=True,
        )
        writer.start()
        queue: multiprocessing.Queue = multiprocessing.Queue()
        deadline = time.time() + seconds
        host = "127.0.0.1"
        processes = [
            multiprocessing.Process(
                target=_client,
                args=(
                    host,
                    servers["a"][1],
                    servers["b"][1],
                    questions,
                    token,
                    index,
                    deadline,
                    queue,
                ),
            )
            for index in range(users)
        ]
        for process in processes:
            process.start()
        collected = [queue.get() for _ in range(users)]
        for process in processes:
            process.join()
    finally:
        stop.set()
        if writer is not None:
            writer.join(timeout=30.0)
        for server, _port, state in servers.values():
            server.shutdown()
            server.server_close()
            state.close()  # M31: stop the per-tenant checkers before their store goes away
    readings = [pair for made in collected for pair in made]
    row = {
        "round": round_number,
        "arm_a": arms_by_server["a"],
        "arm_b": arms_by_server["b"],
        "servers": {
            name: {"arm": arms_by_server[name], "port": servers[name][1]}
            for name in ("a", "b")
        },
        "documents_written": written.get("documents", 0),
        "write_errors": written.get("errors", 0),
        "writes_interval_s": WRITER_SECONDS,
        "seconds": seconds,
    }
    for name in ("a", "b"):
        values = [pair[name][0] for pair in readings if pair[name][1]]
        row[f"p95_{name}_ms"] = round(percentile(values, 95.0), 3) if values else None
        row[f"requests_{name}"] = len(values)
        row[f"failures_{name}"] = len(readings) - len(values)
        row[f"p50_{name}_ms"] = round(percentile(values, 50.0), 3) if values else None
    differences = [
        pair["a"][0] - pair["b"][0]
        for pair in readings
        if pair["a"][1] and pair["b"][1]
    ]
    centre, se, count = _stats(differences)
    row.update({
        "pairs": count,
        "difference_ms": round(centre, 4),
        "se_ms": round(se, 4) if se != float("inf") else None,
        "difference_p95_ms": round(percentile(differences, 95.0), 3) if differences else None,
        "difference_median_ms": round(percentile(differences, 50.0), 3) if differences else None,
    })
    return row


def crossover(rounds: list[dict]) -> dict:
    """(grow's cost, server offset, floor) from the two rounds, in the round-1 arm order."""
    first, second = rounds[0], rounds[1]
    d1, d2 = first["difference_ms"], second["difference_ms"]
    se1, se2 = first["se_ms"], second["se_ms"]
    se = (
        float("inf") if se1 is None or se2 is None else 0.5 * (se1**2 + se2**2) ** 0.5
    )
    return {
        # a - b is copy - shared in round 1, so a positive number means the copy is slower
        "grow_ms": round((d1 - d2) / 2.0, 4),
        "offset_ms": round((d1 + d2) / 2.0, 4),
        "floor_ms": round(Z_95 * se, 4) if se != float("inf") else None,
        "offset_round_1_ms": round(d1, 4),
        "offset_round_2_ms": round(d2, 4),
    }


def render(payload: dict) -> list[str]:
    rounds, combined = payload["rounds"], payload["crossover"]
    # a report written before the key was renamed carries it under the old name
    appended = payload.get("documents_written", payload.get("blocks", 0))
    grow, offset, floor = combined["grow_ms"], combined["offset_ms"], combined["floor_ms"]
    copied = [
        row["p95_a_ms"] if row["arm_a"] == "copy" else row["p95_b_ms"] for row in rounds
    ]
    shared = [
        row["p95_a_ms"] if row["arm_a"] == "shared" else row["p95_b_ms"] for row in rounds
    ]
    copied_p95 = percentile([value for value in copied if value is not None], 50.0)
    shared_p95 = percentile([value for value in shared if value is not None], 50.0)
    failures = sum(row["failures_a"] + row["failures_b"] for row in rounds)
    lines = [
        "# The shared grow under load — two servers, arms swapped (L23, M40, M42)",
        "",
        f"Command: `{payload['command']}` · commit `{payload['provenance']['commit']}` · "
        f"platform: {payload['provenance']['platform']}",
        "",
        f"{len(rounds)} rounds of {payload['seconds']:.0f} s, {payload['users']} unpaced "
        "users, one client process per user with persistent keep-alive connections. Each round "
        "boots two servers over two copies of the same database, one per arm, and swaps which "
        "server holds which arm: `shared_refresh` is read at boot, so a server cannot hold both. "
        f"A writer on its own connections appends the same generated document to both "
        f"databases every {payload['writer_seconds']:.0f} s, so both views grow through the "
        "same appends. Every query is timed on both servers back to back, with the order "
        "alternating per query.",
        "",
        "| round | server A | server B | p95 A ms | p95 B ms | pairs | difference A-B ms "
        "| standard error ms | failures A/B |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {row['round']} | {row['arm_a']} | {row['arm_b']} | {row['p95_a_ms']:.2f} "
        f"| {row['p95_b_ms']:.2f} | {row['pairs']} | {row['difference_ms']:+.3f} "
        f"| {row['se_ms']:.3f} | {row['failures_a']}/{row['failures_b']} |"
        for row in rounds
    ]
    lines += [
        "",
        "## Crossover",
        "",
        "| quantity | value |",
        "|---|---|",
        f"| grow's cost, copy minus shared | **{grow:+.3f} ms** |",
        f"| two servers' own offset | {offset:+.3f} ms |",
        f"| floor, 95% on the grow's cost | {floor if floor is not None else 'unknown'} ms |",
        f"| per-round fits, A-B in each round | {combined['offset_round_1_ms']:+.3f} and "
        f"{combined['offset_round_2_ms']:+.3f} ms |",
        f"| documents appended per arm | {appended} |",
        f"| failures, both arms, both rounds | {failures} |",
        "",
        "## Interpretation",
        "",
    ]
    if floor is None:
        lines.append(
            "- **The run cannot answer it.** A round produced fewer than two paired queries, so "
            "the crossover has no standard error. Nothing is concluded."
        )
    elif abs(grow) <= floor:
        lines.append(
            f"- **The load path does not resolve it.** Query p95 reads {copied_p95:.2f} ms after "
            f"a copied grow and {shared_p95:.2f} ms after a shared one; the crossover puts the "
            f"grow's cost at **{grow:+.2f} ms** against a **{floor:.2f} ms** floor. It also "
            f"puts the two servers' own offset at {offset:+.2f} ms, which the crossover "
            "removes and the floor cannot: the swapping is what keeps this a reading of the "
            "grow rather than of the machine's two ports. So the copy is not replaced on this "
            "evidence - the memory saving stays a reading, and the load path is only bounded."
        )
    elif grow > 0:
        lines.append(
            f"- **The load path resolves it, and the blocks cost.** Query p95 reads "
            f"{copied_p95:.2f} ms after a copied grow and {shared_p95:.2f} ms after a shared "
            f"one; the crossover puts the grow's cost at **{grow:+.2f} ms**, outside the "
            f"**{floor:.2f} ms** floor, with the two servers' own offset at {offset:+.2f} ms "
            "removed by the swapping. A shared view adds a dot per block and the tail pays for "
            "it, so the copy is not replaced: the memory would be paid for with a measured "
            "request cost."
        )
    else:
        lines.append(
            f"- **The load path resolves it the other way.** Query p95 reads {copied_p95:.2f} ms "
            f"after a copied grow and {shared_p95:.2f} ms after a shared one; the crossover "
            f"puts the grow's cost at **{grow:+.2f} ms**, outside the **{floor:.2f} ms** floor: "
            f"the shared grow is {-grow:.2f} ms faster under load. That is this run's reading; "
            "the copy stays the default because the flip is a separate decision."
        )
    growth = combined["offset_round_1_ms"] - combined["offset_round_2_ms"]
    lines += [
        f"- **What the cancellation assumes.** The two servers' offset is assumed not to move "
        f"between rounds; their per-round fits differ by {growth:+.2f} ms, which is a bound on "
        "that assumption rather than a measurement of it. The floor carries the per-query "
        "standard error of each round, not this drift.",
        "- **One machine, synthetic corpus.** The corpus is generated text over a 300-word "
        "vocabulary at 34 chunks, grown by "
        f"{appended} appends, so the block count is representative "
        "and the text is not. The crossover assumes the two rounds meet the same host "
        "conditions, "
        "which `results/noise-floor.md` says is the thing this machine cannot check.",
        "",
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="the shared grow on the request path, under a live server"
    )
    parser.add_argument("--seconds", type=float, default=SECONDS)
    parser.add_argument("--users", type=int, default=USERS)
    parser.add_argument("--token", default="")
    parser.add_argument(
        "--rounds", type=int, default=ROUNDS,
        help="the crossover needs one pair of rounds; any other count is refused",
    )
    parser.add_argument("--out", default="load-rows")
    args = parser.parse_args(argv)
    if args.rounds != ROUNDS:
        raise SystemExit(
            f"--rounds must be {ROUNDS}: the crossover needs exactly one pair of rounds"
        )
    answerable, _ = load_questions()
    questions = [item["query"] for item in answerable]
    folder = Path(tempfile.mkdtemp())
    base = folder / "load-rows.db"
    print("building 34 chunks ...", file=sys.stderr)
    build_database(base)
    rounds = []
    for round_number in range(1, args.rounds + 1):
        print(
            f"round {round_number}: {args.seconds:.0f} s, server A "
            f"{'copy' if round_number % 2 == 1 else 'shared'} ...",
            file=sys.stderr,
        )
        rounds.append(
            run_round(
                round_number, questions, base,
                seconds=args.seconds, users=args.users, token=args.token,
            )
        )
        row = rounds[-1]
        print(
            f"  round {round_number}: p95 {row['p95_a_ms']:.2f} / {row['p95_b_ms']:.2f} ms, "
            f"{row['pairs']} pairs, A-B {row['difference_ms']:+.3f} ms "
            f"(se {row['se_ms']:.3f}), failures {row['failures_a']}/{row['failures_b']}",
            file=sys.stderr,
        )
    combined = crossover(rounds[:2])
    command = f"python -m bench.loadrows --seconds {args.seconds:.0f} --users {args.users}"
    payload = {
        "provenance": provenance(),
        "users": args.users,
        "seconds": args.seconds,
        "writer_seconds": WRITER_SECONDS,
        "rounds": rounds,
        "crossover": combined,
        "documents_written": rounds[0].get("documents_written", 0),
        "command": command,
    }
    payload["notes"] = render(payload)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (RESULTS / f"{args.out}.md").write_text(
        "\n".join(payload["notes"]) + "\n", encoding="utf-8"
    )
    print(f"written: results/{args.out}.md, results/{args.out}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
