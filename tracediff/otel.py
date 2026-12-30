"""Compare two ordinary OTLP/JSON trace exports without a running collector."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .engine import TraceError, validate_run
from .engine.otel_alignment import spare_id
from .engine.validation import MAX_NODES
from .sdk.serializer import Snapshot
from .storage.reader import MAX_BYTES, parse_record


def _invalid(message="Expected OTLP/JSON resourceSpans with one complete trace per file"):
    raise TraceError("INVALID_OTLP", message)


def _objects(parent, name):
    rows = parent.get(name, [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        _invalid()
    return rows


def _fields(obj, keys):
    result = {}
    for attr in _objects(obj, "attributes"):
        key = attr.get("key")
        if not isinstance(key, str):
            _invalid()
        if key not in keys:
            continue
        value = attr.get("value")
        if (
            key in result
            or not isinstance(value, dict)
            or not isinstance(value.get("stringValue"), str)
        ):
            _invalid("Expected unique stringValue attributes")
        result[key] = value["stringValue"]
    return result


def _id(span, name, length):
    value = span.get(name)
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[0-9a-fA-F]+", value)
        or len(value) != length
        or not int(value, 16)
    ):
        _invalid("Expected non-zero hexadecimal OTLP IDs")
    return value.lower()


def _time(span, key):
    value = span.get(key)
    if (
        type(value) not in (str, int)
        or not re.fullmatch("[0-9]{1,20}", str(value))
        or not 0 < int(value) < 2**64
    ):
        _invalid("Expected a positive nanosecond Unix timestamp")
    return int(value)


def _spans(obj, with_io):
    keys = {"tracediff.node_id"}
    if with_io:
        keys.update({"tracediff.input", "tracediff.output"})
    for resource in _objects(obj, "resourceSpans"):
        info = resource.get("resource", {})
        if not isinstance(info, dict):
            _invalid()
        service = _fields(info, {"service.name"}).get("service.name", "service")
        for scope in _objects(resource, "scopeSpans"):
            for span in _objects(scope, "spans"):
                name = span.get("name")
                status = span.get("status", {})
                if not isinstance(name, str) or not name.strip() or not isinstance(status, dict):
                    _invalid()
                code = status.get("code", 0)
                if type(code) is not int or code not in (0, 1, 2):
                    _invalid("OTLP/JSON status.code must be 0, 1 or 2")
                attrs = _fields(span, keys)
                start, end = _time(span, "startTimeUnixNano"), _time(span, "endTimeUnixNano")
                if end < start:
                    _invalid("A span ended before it began")
                parent = None
                if span.get("parentSpanId", "") not in ("", "0" * 16):
                    parent = _id(span, "parentSpanId", 16)
                yield {
                    "id": _id(span, "spanId", 16),
                    "trace": _id(span, "traceId", 32),
                    "key": attrs.get("tracediff.node_id", f"{service}::{name}"),
                    "explicit": "tracediff.node_id" in attrs,
                    "name": name,
                    "start": start,
                    "end": end,
                    "parent": parent,
                    "attrs": attrs,
                    "failed": code == 2,
                }


def _us(ns):
    return (ns + 500) // 1000


def _payload(value):
    # stringValue stores JSON; ordinary non-JSON strings remain text.
    try:
        record = parse_record(b'{"payload":' + value.encode("utf8") + b"}", 1)
        return record["payload"] if len(record) == 1 else value
    except (TraceError, UnicodeError):
        return value


def read_otel(path, label, case, *, with_io=False):
    with Path(path).open("rb") as fp:
        raw = fp.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise TraceError("RUN_TOO_LARGE")
    obj = parse_record(raw, 1)
    spans = []
    for row in _spans(obj, with_io):
        if len(spans) >= MAX_NODES:
            raise TraceError("INVALID_NODE_COUNT")
        spans.append(row)
    if not spans or len({s["trace"] for s in spans}) != 1:
        _invalid()
    # Stable file order breaks ties; trace IDs never participate in cross-run alignment.
    spans.sort(key=lambda s: s["start"])
    explicit = [s["key"] for s in spans if s["explicit"]]
    seen = set(explicit)
    if len(seen) != len(explicit):
        raise TraceError("DUPLICATE_NODE_ID")
    counts = Counter(s["key"] for s in spans if not s["explicit"])
    reserved = seen | counts.keys()
    suffixes = Counter()
    keys = {}
    for s in spans:
        key = s["key"]
        if s["id"] in keys:
            _invalid("Duplicate spanId")
        if not s["explicit"]:
            if key in seen:
                key = spare_id(key, reserved, suffixes)
            else:
                seen.add(key)
        keys[s["id"]] = key
    first = spans[0]["start"]
    last = max(s["end"] for s in spans)
    identity = {"schema_version": 1, "version": label, "case_id": case, "run_id": "otel-" + label}
    nodes = []
    for s in spans:
        attrs = s["attrs"]
        parent = s["parent"]
        if parent and parent not in keys:
            _invalid("Incomplete trace: parent span is missing")
        warnings = []
        if not s["explicit"] and counts[s["key"]] > 1:
            warnings.append("POSITIONAL_ID")
        error = (
            {"type": "SpanError", "message": "[omitted]", "stack": "[omitted]"}
            if s["failed"]
            else None
        )
        inp = out = None
        gaps = {}
        if with_io and "tracediff.input" in attrs and ("tracediff.output" in attrs or error):
            snapshot = Snapshot("full", (), 65536)
            inp = snapshot.take(_payload(attrs["tracediff.input"]), "input")
            if not error:
                out = snapshot.take(_payload(attrs["tracediff.output"]), "output")
            if snapshot.known:
                inp = snapshot.scrub(inp, "input")
            gaps = snapshot.gaps
            warnings.extend(sorted(snapshot.warnings))
        else:
            warnings.append("METADATA_ONLY")
        node = {
            **identity,
            "type": "node",
            "node_id": keys[s["id"]],
            "name": s["name"],
            "parent_id": keys.get(parent),
            "input": inp,
            "output": out,
            "start_us": _us(s["start"] - first),
            "latency_ms": _us(s["end"] - s["start"]) / 1000,
            "status": "error" if error else "ok",
            "error": error,
        }
        if not s["explicit"]:
            node["otel_key"] = s["key"]
            if "input" in gaps:
                node["otel_input_incomplete"] = True
        if gaps:
            node["capture_gaps"] = gaps
        if warnings:
            node["capture_warnings"] = warnings
        nodes.append(node)
    start = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=first // 1000)
    failed = any(n["status"] == "error" and not n["parent_id"] for n in nodes)
    meta = {
        **identity,
        "type": "run_end",
        "origin": "otlp",
        "started_at": start.isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "node_count": len(nodes),
        "duration_ms": _us(last - first) / 1000,
        "status": "error" if failed else "ok",
    }
    result = {"meta": meta, "nodes": nodes}
    validate_run(result)
    return result
