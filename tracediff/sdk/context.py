"""Execution context is task-local; independent runs never share node identities."""

from __future__ import annotations

import os
import traceback
import warnings
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from time import perf_counter_ns

from ..engine.validation import TraceError
from ..storage.writer import RunWriter
from .serializer import Snapshot

_current = ContextVar("tracediff_run", default=None)
_parent = ContextVar("tracediff_parent", default=None)
AUTO = object()


def _warn(error):
    # Never leak I/O, absolute paths or credentials through a secondary diagnostic.
    code = error.code if isinstance(error, TraceError) else type(error).__name__
    with suppress(Exception):
        warnings.warn(f"TraceDiff skipped this run ({code})", RuntimeWarning, stacklevel=4)


class Recording:
    """Handle returned by trace_run. The final .path is visible only after success."""

    def __init__(self, writer, strict, capture, redact_keys, max_chars, enabled):
        self.writer = writer
        self.path = writer.path if writer is not None else None
        self.run_id = writer.run_id if writer is not None else None
        self.strict = strict
        self.snapshot_options = (capture, tuple(redact_keys), max_chars)
        self.enabled = enabled and writer is not None
        self.published = False
        self.pending = 0
        self.failed = False

    def fail(self, exc, business_error=False):
        self.enabled = False
        with suppress(Exception):
            self.writer.abort()
        if self.strict and not business_error:
            raise exc
        _warn(exc)


@contextmanager
def trace_run(
    version: str,
    *,
    case_id: str = "default",
    directory=None,
    strict: bool = False,
    capture: str | None = None,
    redact_keys=(),
    max_chars: int = 65536,
    enabled: bool = True,
):
    """Collect one logical request. Use capture='metadata' to omit I/O and error text."""
    capture = capture or os.getenv("TRACEDIFF_CAPTURE", "full")
    if (
        capture not in ("metadata", "full")
        or type(max_chars) is not int
        or not 64 <= max_chars <= 1_000_000
    ):
        raise TraceError("INVALID_CAPTURE_OPTIONS")
    if isinstance(redact_keys, str):
        redact_keys = (redact_keys,)
    enabled = enabled and os.getenv("TRACEDIFF_DISABLED", "").lower() not in {"1", "true", "yes"}
    try:
        writer = RunWriter(version, case_id, directory, collector="sdk", io=capture == "full")
    except (OSError, RuntimeError) as exc:
        # A removed cwd or unavailable home can fail before start(). Never
        # retry a relative path later, when it could name a different directory.
        if enabled and strict:
            raise
        if enabled:
            _warn(exc)
        writer = None
    rec = Recording(writer, strict, capture, redact_keys, max_chars, enabled)
    if rec.enabled:
        if capture == "full":
            rec.writer.measurement["max_chars"] = max_chars
        try:
            rec.writer.start()
        except Exception as exc:
            rec.fail(exc)
    run_token = _current.set(rec)
    parent_token = _parent.set(None)
    failed = True
    try:
        yield rec
        failed = False
    finally:
        _parent.reset(parent_token)
        _current.reset(run_token)
        if rec.enabled:
            try:
                with rec.writer.lock:
                    if rec.pending:
                        raise TraceError("UNFINISHED_NODES")
                    rec.writer.finish("error" if failed or rec.failed else "ok")
                    rec.published = True
                    rec.enabled = False
            except Exception as exc:
                rec.fail(exc, failed)


class Span:
    """Capture snapshots at set_input/set_output, not after the caller mutates them."""

    def __init__(self, snapshot=None):
        self.snapshot = snapshot
        self._returned_ns = None
        self._marked_error = None
        self.input = None
        self.output = None

    def mark_error(self, exc: BaseException):
        """Record a returned failure without raising or changing control flow."""
        if not isinstance(exc, BaseException):
            raise TypeError("mark_error expects an exception instance")
        self._marked_error = exc

    def set_input(self, value):
        if self.snapshot:
            self.input = self.snapshot.take(value, "input")
        return value

    def _returned(self, value):
        # Decorated calls stop at the function boundary, before snapshot serialization.
        self._returned_ns = perf_counter_ns()
        self.set_output(value)

    def set_output(self, value):
        if self.snapshot:
            self.output = self.snapshot.take(value, "output")
        return value


def _error(exc, snap):
    if exc is None:
        return None
    if snap.mode == "metadata":
        message = stack = "[omitted]"
    else:
        try:
            message = snap.text(str(exc))
            stack = snap.text(
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            )
            if max(len(message), len(stack)) > snap.max_chars:
                snap.warnings.add("TRUNCATED")
                message = message[: snap.max_chars]
                stack = stack[-snap.max_chars :]
        except Exception:
            message = stack = "[unavailable]"
    return {"type": type(exc).__name__, "message": message, "stack": stack}


@contextmanager
def node_context(spec, inputs=None):
    rec = _current.get()
    if rec is None:
        with trace_run(spec.version or "default"):
            with node_context(spec, inputs) as span:
                yield span
        return
    if rec.enabled and spec.version is not None and rec.writer.identity["version"] != spec.version:
        rec.fail(TraceError("MIXED_VERSION"))
    if not rec.enabled:
        yield Span()
        return
    with rec.writer.lock:
        rec.pending += 1
    snap = Snapshot(*rec.snapshot_options)
    span = Span(snap)
    span.set_input(inputs)
    tags = snap.take(spec.tags)
    parent = _parent.get() if spec.parent_id is AUTO else spec.parent_id
    token = _parent.set(spec.node_id)
    error = None
    start = perf_counter_ns()
    try:
        yield span
    except BaseException as exc:
        error = exc
        raise
    finally:
        stop = span._returned_ns or perf_counter_ns()
        _parent.reset(token)
        try:
            failure = error if error is not None else span._marked_error
            details = _error(failure, snap)
            record = {
                **rec.writer.identity,
                "type": "node",
                "name": spec.name,
                "node_id": spec.node_id,
                "parent_id": parent,
                "depends_on": list(spec.depends_on),
                "start_us": (start - rec.writer.start_ns) // 1000,
                "latency_ms": (stop - start) // 1000 / 1000,
                "status": "error" if failure is not None else "ok",
                "error": details,
                "input": snap.scrub(span.input, "input"),
                "output": None if failure is not None else snap.scrub(span.output, "output"),
                "tags": snap.scrub(tags) if isinstance(tags, dict) else {},
            }
            if snap.warnings:
                record["capture_warnings"] = sorted(snap.warnings)
                if snap.mode == "full":
                    # {} distinguishes tag/exception-only truncation from legacy
                    # records whose warnings have no field attribution.
                    if failure is not None:
                        snap.gaps.pop("output", None)
                    record["capture_gaps"] = snap.gaps
            with rec.writer.lock:
                if rec.enabled:
                    rec.writer.append(record)
        except Exception as problem:
            rec.fail(problem, error is not None)
        finally:
            with rec.writer.lock:
                rec.pending -= 1
