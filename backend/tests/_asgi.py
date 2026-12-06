"""A tiny way to call a FastAPI app in a test without a network or an extra client library."""

import asyncio
import json


def call(app, method: str, path: str, body: dict | None = None, headers: dict | None = None, all_headers: list | None = None) -> tuple[int, dict, object]:
    """Send one request straight into `app`. Returns (status, response headers in lower case, parsed JSON body, the text when it is not JSON, or None)."""
    path, _, query = path.partition("?")
    payload = json.dumps(body).encode() if body is not None else b""
    raw_headers = [(b"host", b"testserver"), (b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    raw_headers += [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
        "raw_path": path.encode(), "query_string": query.encode(), "headers": raw_headers, "client": ("127.0.0.1", 1),
        "server": ("testserver", 80), "scheme": "http", "root_path": "",
    }
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    response_headers = {k.decode().lower(): v.decode() for m in sent if m["type"] == "http.response.start" for k, v in m["headers"]}
    if all_headers is not None:
        all_headers.extend((k.decode().lower(), v.decode()) for m in sent if m["type"] == "http.response.start" for k, v in m["headers"])
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    if not data:
        return status, response_headers, None
    try:
        return status, response_headers, json.loads(data)
    except ValueError:
        return status, response_headers, data.decode()
