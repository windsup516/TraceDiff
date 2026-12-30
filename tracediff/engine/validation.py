"""Validate v1 traces without trusting file paths, record order or the client."""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal
from graphlib import CycleError, TopologicalSorter
from typing import Any

MAX_NODES = 5000
MAX_DEPTH = 64


class TraceError(ValueError):
    """A stable code for CLI/API consumers; messages never interpolate raw I/O."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(message or code.replace("_", " ").lower())


def _number(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1e15 and math.isfinite(value)


def check_ms(ms: Any, code: str = "INVALID_LATENCY") -> None:
    if not _number(ms) or (Decimal(str(ms)) * 1000) % 1:
        raise TraceError(code, "Expected finite, non-negative milliseconds (up to 3 decimals)")


def check_thresholds(threshold_pct: float, min_delta_ms: float) -> None:
    if not _number(threshold_pct):
        raise TraceError("INVALID_THRESHOLD")
    check_ms(min_delta_ms, "INVALID_MIN_DELTA")


def _label(x: Any) -> bool:
    return isinstance(x, str) and 0 < len(x) <= 512 and x.isprintable() and bool(x.strip())


def _json(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise TraceError("NESTING_LIMIT")
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise TraceError("INVALID_JSON_VALUE")
            _json(k, depth + 1)
            _json(v, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _json(item, depth + 1)
    elif isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise TraceError("INVALID_UNICODE") from exc
    elif value is not None and not (
        type(value) in (int, bool) or (type(value) is float and math.isfinite(value))
    ):
        raise TraceError("INVALID_JSON_VALUE")


def parents(node: dict | None) -> list[str]:
    if node is None:
        return []
    primary = node["parent_id"]
    return sorted(([primary] if primary is not None else []) + node.get("depends_on", []))


def _common(obj: Any, kind: str) -> None:
    if not isinstance(obj, dict) or obj.get("type") != kind:
        raise TraceError("INVALID_RECORD")
    if type(obj.get("schema_version")) is not int or obj["schema_version"] != 1:
        raise TraceError("UNSUPPORTED_SCHEMA_VERSION")
    if not all(_label(obj.get(k)) for k in ("version", "case_id", "run_id")):
        raise TraceError("INVALID_IDENTITY")
    if obj.get("status") not in ("ok", "error"):
        raise TraceError("INVALID_STATUS")


def validate_meta(meta: dict) -> None:
    _common(meta, "run_end")
    check_ms(meta.get("duration_ms"))
    if type(meta.get("node_count")) is not int or not 0 <= meta["node_count"] <= MAX_NODES:
        raise TraceError("INVALID_NODE_COUNT")
    try:
        dt = datetime.fromisoformat(meta["started_at"].replace("Z", "+00:00"))
        if dt.utcoffset() is None:
            raise ValueError
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise TraceError("INVALID_TIMESTAMP") from exc
    _json(meta)


def validate_node(n: dict) -> None:
    _common(n, "node")
    if not all(_label(n.get(k)) for k in ("node_id", "name")):
        raise TraceError("INVALID_NODE_ID")
    if not {"input", "output", "parent_id", "error"} <= n.keys():
        raise TraceError("MISSING_FIELD")
    check_ms(n.get("latency_ms"))
    if type(n.get("start_us")) is not int or not 0 <= n["start_us"] <= 10**18:
        raise TraceError("INVALID_START")
    notes = n.get("capture_warnings", [])
    if not isinstance(notes, list) or not all(_label(x) for x in notes):
        raise TraceError("INVALID_CAPTURE_WARNINGS")
    if not isinstance(n.get("tags", {}), dict):
        raise TraceError("INVALID_TAGS")
    if n["parent_id"] is not None and not _label(n["parent_id"]):
        raise TraceError("INVALID_PARENT")
    deps = n.get("depends_on", [])
    if not isinstance(deps, list) or not all(_label(d) for d in deps):
        raise TraceError("INVALID_PARENT")
    pred = parents(n)
    if len(pred) != len(set(pred)):
        raise TraceError("DUPLICATE_PARENT")
    if n["node_id"] in pred:
        raise TraceError("SELF_REFERENCE")
    error = n["error"]
    if n["status"] == "error":
        if (
            n["output"] is not None
            or not isinstance(error, dict)
            or not all(isinstance(error.get(k), str) for k in ("type", "message", "stack"))
        ):
            raise TraceError("INVALID_ERROR")
    elif error is not None:
        raise TraceError("INVALID_ERROR")
    _json(n)


def validate_run(run: dict) -> dict[str, dict]:
    """Return a checked node index. Incoming rows may be in any completion order."""
    if not isinstance(run, dict) or not isinstance(run.get("nodes"), list) or not run.get("meta"):
        raise TraceError("INCOMPLETE_RUN")
    meta = run["meta"]
    validate_meta(meta)
    if meta["node_count"] != len(run["nodes"]):
        raise TraceError("NODE_COUNT_MISMATCH")
    index = {}
    for n in run["nodes"]:
        validate_node(n)
        for k in ("run_id", "case_id", "version"):
            if n[k] != meta[k]:
                raise TraceError("MIXED_" + k.upper())
        if n["node_id"] in index:
            raise TraceError("DUPLICATE_NODE_ID")
        index[n["node_id"]] = n
    graph = {k: parents(v) for k, v in index.items()}
    if any(parent not in index for pred in graph.values() for parent in pred):
        raise TraceError("MISSING_PARENT")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise TraceError("CYCLE") from exc
    return index
