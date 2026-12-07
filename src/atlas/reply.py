"""The one place a response is written, whatever its content type (FR-20..FR-23, M48).

Split out of `handler.py` when the Prometheus route pushed that module over the 200-line
ceiling. JSON, the demo page and the scrape text all come through here, so a new route cannot
forget `Content-Length` - which is not a style point: the server speaks HTTP/1.1 keep-alive, and
a body without a declared length hangs the next request on that connection (the M5 finding).
"""

from __future__ import annotations

import json


def send(
    handler, status: int, body: bytes, kind: str, headers: dict | None = None
) -> None:
    """Write one complete response and record the status the dispatcher counts."""
    handler._status_sent = status
    handler.send_response(status)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(body)))
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(body)


def json_body(handler, status: int, payload: dict, headers: dict | None = None) -> None:
    """The JSON envelope every answer and every documented failure uses."""
    send(
        handler,
        status,
        json.dumps(payload).encode("utf-8"),
        "application/json; charset=utf-8",
        headers,
    )
