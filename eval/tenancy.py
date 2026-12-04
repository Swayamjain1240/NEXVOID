"""Two tokens, two tenants: what `ATLAS_API_TOKENS` changes (M35, NFR-09).

L7 said one shared token reads every tenant, because `X-Tenant` selects a tenant and the token
only gates the request. `ATLAS_API_TOKENS` makes the token *name* its tenant; this script boots
the same server twice - once with the shared token, once with the map - and sends the same
requests to both, so the difference between the columns is the map and not the harness.

A refusal still counts as a read here: an answer with `refused: true` tells another tenant that
a document exists. So the leak count is "requests that answered for a tenant the token does not
name", not "answers that were returned".

Writes `results/tenancy.md` and `results/tenancy.json`.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from atlas.config import SETTINGS  # noqa: E402
from atlas.metrics import METRICS  # noqa: E402
from atlas.server import ServerState, make_server  # noqa: E402
from atlas.store import Store  # noqa: E402
from eval.run_eval import CORPUS, RESULTS, provenance  # noqa: E402

QUESTION = "What is the minimum attendance to stay enrolled?"
OTHER = "hostel"
SCOPES = {"tok-campus": "campus", "tok-hostel": OTHER}

# (arm, token, X-Tenant header, expected status, what the row shows)
PROBES = (
    ("shared", "shared-token", "campus", 200, "the shared token reads the default tenant"),
    ("shared", "shared-token", OTHER, 200, "and every other tenant: L7's gap, still open"),
    ("shared", "wrong-token", "campus", 401, "a wrong token is refused"),
    ("map", "tok-campus", "campus", 200, "a scoped token reads the tenant it names"),
    ("map", "tok-hostel", OTHER, 200, "each tenant's token reads its own tenant"),
    ("map", "tok-campus", OTHER, 403, "and nothing else: TENANT_FORBIDDEN"),
    ("map", "tok-hostel", None, 403, "a missing header is the configured default"),
    ("map", "unknown-token", "campus", 401, "an unknown token is still AUTH_REQUIRED"),
)


def _boot(tmp: Path, settings, name: str) -> tuple[object, str, ServerState]:
    """Fresh DB + corpus, one document in the other tenant, real server on an ephemeral port."""
    db = tmp / f"{name}.db"
    store = Store(str(db))
    paths = sorted(CORPUS.glob("*.md"))
    for path in paths:
        store.upsert_document(tenant_id=SETTINGS.default_tenant, path=path)
    store.upsert_document(tenant_id=OTHER, path=paths[0])
    store.close()
    state = ServerState(str(db), settings=settings)
    server = make_server(("127.0.0.1", 0), state)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}", state


def _call(base: str, token: str, tenant: str | None) -> tuple[int, dict]:
    query = urllib.parse.quote(QUESTION)
    request = urllib.request.Request(f"{base}/v1/ask?q={query}")
    request.add_header("Authorization", f"Bearer {token}")
    if tenant is not None:
        request.add_header("X-Tenant", tenant)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def main() -> int:
    METRICS.reset()
    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for arm, settings in (
            ("shared", dataclasses.replace(SETTINGS, api_token="shared-token", api_tokens={})),
            ("map", dataclasses.replace(SETTINGS, api_token="", api_tokens=SCOPES)),
        ):
            server, base, state = _boot(root, settings, arm)
            try:
                for name, token, tenant, expected, shows in PROBES:
                    if name != arm:
                        continue
                    status, payload = _call(base, token, tenant)
                    rows.append(
                        {
                            "arm": arm,
                            "token": token,
                            "tenant": tenant,
                            "expected": expected,
                            "status": status,
                            "code": payload.get("error", {}).get("code", ""),
                            "shows": shows,
                            "pass": status == expected,
                        }
                    )
            finally:
                server.shutdown()
                state.store.close()
                server.server_close()

    # A leak is a request answered for a tenant its token does not name: under the map,
    # `tok-campus` asking for `hostel` must not answer.
    leaks = [
        row
        for row in rows
        if row["arm"] == "map"
        and row["status"] == 200
        and row["tenant"] != SCOPES.get(row["token"])
    ]
    payload = {
        "provenance": provenance(),
        "method": (__doc__ or "").strip(),
        "base": "ephemeral loopback port, one server per arm",
        "scopes": SCOPES,
        "rows": rows,
        "leaks_under_the_map": len(leaks),
        "all_pass": all(row["pass"] for row in rows) and not leaks,
    }
    (RESULTS / "tenancy.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "# Per-token tenancy, probed against the real server (M35)",
        "",
        f"Command: `python -m eval.tenancy` · commit `{payload['provenance']['commit']}` · "
        f"corpus `{payload['provenance']['corpus']}`",
        "",
        "The same server code is started twice - once with `ATLAS_API_TOKEN` alone, once with",
        "`ATLAS_API_TOKENS` - and the same requests are sent to both. A refusal counts as a",
        "read: an answer with `refused: true` still tells another tenant that a document exists.",
        "",
        "| arm | token | X-Tenant | expected | actual | code | verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['arm']} | {row['token']} | {row['tenant'] or '(default)'} | "
            f"{row['expected']} | {row['status']} | {row['code'] or '-'} | "
            f"{'PASS' if row['pass'] else 'FAIL'} - {row['shows']} |"
        )
    lines += [
        "",
        f"Leaks under the map: **{payload['leaks_under_the_map']}** requests answered for a "
        "tenant their token does not name.",
        "",
        "Under the shared token the same cross-tenant request is a **200**: L7 is still open for",
        "that variable, and the map is what closes it for the tokens it names.",
        "",
        f"Verdict: **{'PASS' if payload['all_pass'] else 'FAIL'}**",
    ]
    (RESULTS / "tenancy.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for line in lines:
        print(line)
    return 0 if payload["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
