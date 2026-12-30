import asyncio
import contextvars

import pytest

from tracediff import load_run, trace_node, trace_run
from tracediff.asgi import TraceMiddleware


async def simulate(tmp_path, status=200, capture="metadata", sample_rate=1, explode=False):
    sent = []
    scope = {
        "type": "http",
        "path": "/customer/private-value",
        "query_string": b"private-value",
        "method": "POST",
        "headers": [(b"authorization", b"private-value")],
    }

    async def receive():
        return {"type": "http.request", "body": b"private-value"}

    async def send(m):
        sent.append(m)

    @trace_node("worker")
    async def worker():
        if explode:
            raise LookupError("private-value")

    async def handler(scope, receive, send):
        await receive()
        await worker()
        await send({"type": "http.response.start", "status": status})
        await send({"type": "http.response.body", "body": b"private-", "more_body": True})
        await send({"type": "http.response.body", "body": b"value", "more_body": False})

    app = TraceMiddleware(
        handler,
        version="v1",
        case_id="checkout",
        directory=tmp_path,
        capture=capture,
        sample_rate=sample_rate,
    )
    await app(scope, receive, send)
    return sent


def test_asgi_streaming_no_private_data(tmp_path):
    sent = asyncio.run(simulate(tmp_path, capture="full"))
    assert len(sent) == 3 and sent[2]["body"] == b"value"
    (path,) = tmp_path.glob("*/*.jsonl")
    assert "private-value" not in path.read_text()
    data = load_run(path)
    worker, root = data["nodes"]
    assert worker["parent_id"] == root["node_id"] == "http.request"
    assert root["input"] == {"method": "POST"}
    assert root["output"] == {"status_code": 200, "response_bytes": 13}


def test_asgi_metadata_by_default_and_http_error(tmp_path):
    assert asyncio.run(simulate(tmp_path, status=503))[0]["status"] == 503
    (path,) = tmp_path.glob("*/*.jsonl")
    data = load_run(path)
    assert data["meta"]["status"] == "error"
    root = data["nodes"][-1]
    assert root["input"] is None and root["status"] == "error"
    assert root["error"]["type"] == "HTTPStatusError"


def test_asgi_bubble_failure(tmp_path):
    with pytest.raises(LookupError):
        asyncio.run(simulate(tmp_path, explode=True))
    (path,) = tmp_path.glob("*/*.jsonl")
    assert "private-value" not in path.read_text()
    assert load_run(path)["meta"]["status"] == "error"


def test_sampling_zero_never_opens_implicit_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACEDIFF_DIR", str(tmp_path))
    assert asyncio.run(simulate(tmp_path, sample_rate=0))[0]["status"] == 200
    assert not list(tmp_path.rglob("*"))


def test_asgi_non_http_passthrough(tmp_path):
    async def app(scope, receive, send):
        return "lifespan"

    mw = TraceMiddleware(app, version="v1", directory=tmp_path)
    assert asyncio.run(mw({"type": "lifespan"}, None, None)) == "lifespan"
    assert not list(tmp_path.rglob("*"))


@pytest.mark.parametrize("rate", [-0.1, 2, float("nan")])
def test_invalid_rate(rate):
    with pytest.raises(ValueError):
        TraceMiddleware(None, version="v1", sample_rate=rate)


def test_dynamic_scopes_do_not_leak_contextvars():
    def work():
        start = len(contextvars.copy_context())
        for i in range(200):
            with trace_run("v", enabled=False), trace_node(str(i)):
                pass
        assert len(contextvars.copy_context()) <= start + 1

    contextvars.Context().run(work)
