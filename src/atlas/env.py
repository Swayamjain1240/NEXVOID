"""Environment parsing helpers for `config.py` (ATL-SwDD-001 s.8).

Split out of `config.py` so each file keeps one responsibility inside the 200-line
ceiling: this module parses the environment, and `config.py` holds the settings. It is
stdlib only, and only `config.py` imports it.
"""

from __future__ import annotations

import os


def env_number(name: str, default, cast):
    """An env var that must parse: a typo refuses to start, with the variable named."""
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return cast(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a number, not {raw!r}") from error


def token_scopes(raw: str) -> dict[str, str]:
    """M35: `token=tenant,token2=tenant2`; an unset variable keeps one shared token (L7).

    A part that is not `token=tenant` is dropped rather than guessed at: a token with no
    tenant cannot be scoped, and a typo in the variable should not open a tenant.
    """
    scopes: dict[str, str] = {}
    for part in raw.split(","):
        token, separator, tenant = part.partition("=")
        token, tenant = token.strip(), tenant.strip()
        if separator and token and tenant:
            scopes[token] = tenant
    return scopes
