"""Optional pure-ASGI integration. Does not buffer or inspect request/response bodies."""

from __future__ import annotations

from random import SystemRandom

from .sdk import trace_node, trace_run

_rng = SystemRandom()


class HTTPStatusError(Exception):
    """An HTTP failure returned by the app, not an exception raised by the middleware."""


class TraceMiddleware:
    """One sampled run per HTTP request. Use a fixed, non-sensitive case name.

    Built-in capture is limited to method and response metadata even in full mode.
    In full mode, any nested @trace_node also snapshots its own arguments and output.
    """

    def __init__(
        self,
        app,
        *,
        version: str,
        case_id: str = "http",
        directory=None,
        sample_rate: float = 1.0,
        capture: str = "metadata",
        redact_keys=(),
    ):
        if type(sample_rate) not in (float, int) or not 0 <= sample_rate <= 1:
            raise ValueError("sample_rate must be between 0 and 1")
        if capture not in ("metadata", "full"):
            raise ValueError("capture must be 'metadata' or 'full'")
        self.app = app
        self.sample_rate = sample_rate
        self.options = {
            "version": version,
            "case_id": case_id,
            "directory": directory,
            "capture": capture,
            "redact_keys": redact_keys,
        }

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        sampled = self.sample_rate == 1 or (
            self.sample_rate > 0 and _rng.random() < self.sample_rate
        )
        with trace_run(**self.options, enabled=sampled) as run:
            # Keep a disabled context active so nested decorators cannot start implicit captures.
            if not run.enabled:
                return await self.app(scope, receive, send)
            status = None
            size = 0

            async def counted(message):
                nonlocal status, size
                if message["type"] == "http.response.start":
                    status = message["status"]
                elif message["type"] == "http.response.body":
                    size += len(message.get("body", b""))
                await send(message)

            with trace_node("HTTP request", node_id="http.request") as span:
                span.set_input({"method": scope["method"]})
                result = await self.app(scope, receive, counted)
                if status is None or status >= 500:
                    span.mark_error(HTTPStatusError(f"HTTP {status}" if status else "No response"))
                    run.failed = True
                else:
                    span.set_output({"status_code": status, "response_bytes": size})
                return result
