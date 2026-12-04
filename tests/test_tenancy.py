"""Per-token tenancy (M35, NFR-09): the token names the tenant it may read.

L7 said one shared token reads every tenant, because `X-Tenant` selects the tenant and the
token only gates the request. `ATLAS_API_TOKENS` closes that for the tokens it names. Both
directions matter: a wrong token is still 401, and a right token asking for another tenant
is 403 rather than an answer - a 200 there would be the leak L7 described.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from atlas.config import SETTINGS, _token_scopes
from atlas.metrics import METRICS
from atlas.server import ServerState, make_handler
from atlas.store import Store
from tests.conftest import MINI_CORPUS

TOKENS = {"tok-campus": "campus", "tok-hostel": "hostel"}


def _boot(tmp_path, settings):
    db = tmp_path / "atlas-tenancy.db"
    store = Store(str(db), settings=settings)
    for name, content in MINI_CORPUS.items():
        doc = tmp_path / name
        doc.write_text(content, encoding="utf-8")
        tenant = "other" if name == "hostel-rules.md" else "campus"
        store.upsert_document(tenant_id=tenant, path=doc)
    store.close()
    state = ServerState(str(db), settings=settings)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}", server, state


def _ask(base_url: str, token: str, tenant: str | None) -> tuple[int, dict]:
    request = urllib.request.Request(base_url + "/v1/ask?q=attendance")
    request.add_header("Authorization", f"Bearer {token}")
    if tenant is not None:
        request.add_header("X-Tenant", tenant)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


@pytest.fixture
def scoped(tmp_path):
    settings = dataclasses.replace(
        SETTINGS, api_token="", api_tokens=TOKENS, confidence_theta=0.0
    )
    base_url, server, state = _boot(tmp_path, settings)
    METRICS.reset()
    yield base_url
    server.shutdown()
    state.store.close()
    server.server_close()


def test_a_scoped_token_reads_the_tenant_it_names(scoped):
    for token, tenant in TOKENS.items():
        status, _ = _ask(scoped, token, tenant)
        assert status == 200, (token, tenant)


def test_a_scoped_token_asking_another_tenant_is_403(scoped):
    status, payload = _ask(scoped, "tok-campus", "hostel")
    assert status == 403
    assert payload["error"]["code"] == "TENANT_FORBIDDEN"


def test_a_missing_header_is_the_configured_default(scoped):
    """No header means the default tenant, so the default tenant's token is the only one served."""
    assert _ask(scoped, "tok-hostel", None)[0] == 403
    status, payload = _ask(scoped, "tok-campus", None)
    assert status == 200 and payload["query"] == "attendance"


def test_an_unknown_token_is_still_401(scoped):
    status, payload = _ask(scoped, "not-a-token", "campus")
    assert status == 401
    assert payload["error"]["code"] == "AUTH_REQUIRED"


def test_the_map_wins_over_the_shared_token(tmp_path):
    """Both variables set means the narrow one applies, not the wider one beside it."""
    settings = dataclasses.replace(
        SETTINGS, api_token="shared", api_tokens=TOKENS, confidence_theta=0.0
    )
    base_url, server, state = _boot(tmp_path, settings)
    try:
        assert _ask(base_url, "shared", "campus")[0] == 401
        assert _ask(base_url, "tok-campus", "campus")[0] == 200
    finally:
        server.shutdown()
        state.store.close()
        server.server_close()


def test_the_shared_token_still_spans_tenants_without_a_map(tmp_path):
    """L7, still open: with only the shared token, any tenant's header is served."""
    settings = dataclasses.replace(
        SETTINGS, api_token="shared", api_tokens={}, confidence_theta=0.0
    )
    base_url, server, state = _boot(tmp_path, settings)
    try:
        assert _ask(base_url, "shared", "hostel")[0] == 200
    finally:
        server.shutdown()
        state.store.close()
        server.server_close()


def test_the_variable_parses_into_a_map():
    assert _token_scopes(" a=campus , bad , b=hostel ") == {"a": "campus", "b": "hostel"}
    assert _token_scopes("") == {}
    assert _token_scopes("=campus") == {}
    assert _token_scopes("tok=") == {}
