"""Validate v1 traces without trusting file paths, record order or the client."""

from __future__ import annotations

import math
import re
from datetime import datetime
from decimal import Decimal
from graphlib import CycleError, TopologicalSorter
from typing import Any

from .measurement import COMMANDS, MAX_IO_LIMIT, MODE, PROFILERS, RUNTIME

MAX_NODES = 5000
MAX_DEPTH = 64
SCOPES = ("module", "class", "function")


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
    if "measurement" in meta:
        stamp = meta["measurement"]
        if (
            not isinstance(stamp, dict)
            or stamp.keys() - {"io_limit", "max_chars"} not in (set(MODE), set(MODE + RUNTIME))
            or (
                "max_chars" in stamp
                and (
                    type(stamp["max_chars"]) is not int
                    or not 64 <= stamp["max_chars"] <= 1_000_000
                    or not stamp["io"]
                    or stamp["collector"] != "sdk"
                )
            )
            or (
                "io_limit" in stamp
                and (
                    type(stamp["io_limit"]) is not int
                    or not 1 <= stamp["io_limit"] <= MAX_IO_LIMIT
                    or not stamp["io"]
                    or stamp["collector"] not in PROFILERS
                )
            )
            or stamp["collector"] not in (*PROFILERS, "sdk", *COMMANDS)
            or (stamp["collector"] == "exec" and stamp["io"])
            or (stamp["collector"] in ("exec-text", "exec-json") and not stamp["io"])
            or type(stamp["lines"]) is not bool
            or type(stamp["io"]) is not bool
            or (stamp["lines"] and stamp["collector"] != "settrace")
            or any(
                not isinstance(stamp[k], str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", stamp[k])
                for k in RUNTIME
                if k in stamp
            )
        ):
            raise TraceError("INVALID_MEASUREMENT")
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


def _profile(n):
    if "profile" in n:
        p = n["profile"]
        if not isinstance(p, dict) or not _label(p.get("file")) or not _label(p.get("code_hash")):
            raise TraceError("INVALID_PROFILE")
        for key in ("calls", "line", "end_line"):
            if type(p.get(key)) is not int or p[key] < 1:
                raise TraceError("INVALID_PROFILE")
        if (
            p["end_line"] < p["line"]
            or ("scope" in p and p["scope"] not in SCOPES)
            or type(p.get("io_count")) is not int
            or not 0 <= p["io_count"] <= p["calls"]
            or not isinstance(p.get("callers"), dict)
            or any(not _label(k) or type(v) is not int or v < 1 for k, v in p["callers"].items())
        ):
            raise TraceError("INVALID_PROFILE")
        for key in ("self_ms", "mean_ms", "max_ms"):
            check_ms(p.get(key))
        if "unobservable_lines" in p:
            unknown = p["unobservable_lines"]
            if (
                not isinstance(unknown, list)
                or any(type(x) is not int or not p["line"] <= x <= p["end_line"] for x in unknown)
                or unknown != sorted(set(unknown))
            ):
                raise TraceError("INVALID_PROFILE")
        if "hit_lines" in p:
            hits = p["hit_lines"]
            if (
                not isinstance(hits, list)
                or any(type(x) is not int or x < 1 for x in hits)
                or hits != sorted(set(hits))
                or p.get("line_metrics")
            ):
                raise TraceError("INVALID_PROFILE")
        if "call_us" in p and (
            not isinstance(p["call_us"], list)
            or len(p["call_us"]) > min(p["calls"], 128)
            or any(type(x) is not int or x < 0 for x in p["call_us"])
        ):
            raise TraceError("INVALID_PROFILE")
        if "max_call" in p and (
            type(p["max_call"]) is not int or not 1 <= p["max_call"] <= p["calls"]
        ):
            raise TraceError("INVALID_PROFILE")
        for key, size in (("line_metrics", 3), ("intervals", 2)):
            if not isinstance(p.get(key), list) or any(
                not isinstance(row, list)
                or len(row) != size
                or any(type(x) is not int or x < 0 for x in row)
                for row in p[key]
            ):
                raise TraceError("INVALID_PROFILE")
        if (
            len(p["intervals"]) > 128
            or any(not no or not hits for no, hits, _ in p["line_metrics"])
            or len({row[0] for row in p["line_metrics"]}) != len(p["line_metrics"])
            or set(p.get("unobservable_lines", ())).intersection(p.get("hit_lines", ()))
            or set(p.get("unobservable_lines", ())).intersection(
                row[0] for row in p["line_metrics"]
            )
        ):
            raise TraceError("INVALID_PROFILE")
    if "source_format" in n and (n["source_format"] != "logical-v1" or "source_index" not in n):
        raise TraceError("INVALID_SOURCE")
    if "source_index" in n:
        if not isinstance(n["source_index"], list):
            raise TraceError("INVALID_SOURCE")
        for s in n["source_index"]:
            if not isinstance(s, dict) or not all(
                _label(s.get(k)) for k in ("id", "file", "name", "hash")
            ):
                raise TraceError("INVALID_SOURCE")
            if (
                not isinstance(s.get("lines"), list)
                or ("scope" in s and s["scope"] not in SCOPES)
                or any(type(s.get(key)) is not int or s[key] < 1 for key in ("line", "end_line"))
                or s["end_line"] < s["line"]
            ):
                raise TraceError("INVALID_SOURCE")
            for line in s["lines"]:
                if (
                    not isinstance(line, list)
                    or len(line) not in (2, 3)
                    or type(line[0]) is not int
                    or not s["line"] <= line[0] <= s["end_line"]
                    or not _label(line[1])
                    or (len(line) == 3 and not isinstance(line[2], str))
                ):
                    raise TraceError("INVALID_SOURCE")

            if "bindings" in s:
                available = {line[0] for line in s["lines"]}
                if not isinstance(s["bindings"], list):
                    raise TraceError("INVALID_SOURCE")
                for mark in s["bindings"]:
                    if (
                        not isinstance(mark, list)
                        or len(mark) != 3
                        or type(mark[0]) is not int
                        or mark[0] not in available
                        or mark[1] not in ("definition", "decorator")
                        or not _label(mark[2])
                    ):
                        raise TraceError("INVALID_SOURCE")
                    available.remove(mark[0])


def _pointer(value, pointer):
    """A gap describes an existing recorded value, never an arbitrary filter."""
    if not isinstance(pointer, str) or len(pointer) > 1024:
        return False
    if not pointer:
        return True
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        return False
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif (
            isinstance(value, list)
            and len(key) <= len(str(len(value)))
            and re.fullmatch(r"0|[1-9][0-9]*", key)
            and int(key) < len(value)
        ):
            value = value[int(key)]
        else:
            return False
    return True


def validate_node(n: dict) -> None:
    _common(n, "node")
    if not all(_label(n.get(k)) for k in ("node_id", "name")):
        raise TraceError("INVALID_NODE_ID")
    if not {"input", "output", "parent_id", "error"} <= n.keys():
        raise TraceError("MISSING_FIELD")
    check_ms(n.get("latency_ms"))
    if type(n.get("start_us")) is not int or not 0 <= n["start_us"] <= 10**18:
        raise TraceError("INVALID_START")
    if "process" in n:
        p = n["process"]
        if (
            not isinstance(p, dict)
            or p.keys() != {"exit_code", "stdout"}
            or type(p["exit_code"]) is not int
            or not -(2**31) <= p["exit_code"] < 2**32
            or (p["exit_code"] == 0) != (n["status"] == "ok")
            or p["stdout"] not in (None, "text", "json")
            or n["node_id"] != "process"
            or n["start_us"] != 0
            or n["parent_id"] is not None
            or n.get("depends_on")
            or n["input"] is not None
            or (p["stdout"] is None and n["output"] is not None)
        ):
            raise TraceError("INVALID_PROCESS")
    if "otel_key" in n and not _label(n["otel_key"]):
        raise TraceError("INVALID_NODE_ID")
    notes = n.get("capture_warnings", [])
    if not isinstance(notes, list) or not all(_label(x) for x in notes):
        raise TraceError("INVALID_CAPTURE_WARNINGS")
    if "capture_gaps" in n:
        gaps = n["capture_gaps"]
        if not isinstance(gaps, dict) or gaps.keys() - {"input", "output"}:
            raise TraceError("INVALID_CAPTURE_GAPS")
        for field, paths in gaps.items():
            if (
                not isinstance(paths, list)
                or not 1 <= len(paths) <= 128 * MAX_IO_LIMIT
                or not all(_pointer(n[field], p) for p in paths)
                or len(set(paths)) != len(paths)
            ):
                raise TraceError("INVALID_CAPTURE_GAPS")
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
    _profile(n)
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
    symbols = set()
    for n in run["nodes"]:
        validate_node(n)
        for symbol in n.get("source_index", []):
            if symbol["id"] in symbols:
                raise TraceError("INVALID_SOURCE")
            symbols.add(symbol["id"])
        for k in ("run_id", "case_id", "version"):
            if n[k] != meta[k]:
                raise TraceError("MIXED_" + k.upper())
        if n["node_id"] in index:
            raise TraceError("DUPLICATE_NODE_ID")
        index[n["node_id"]] = n
    collector = meta.get("measurement", {}).get("collector")
    process = index.get("process", {}).get("process")
    if collector in COMMANDS or process is not None:
        mode = {"exec-text": "text", "exec-json": "json"}.get(collector)
        if (
            collector not in COMMANDS
            or not process
            or process["stdout"] != mode
            or index["process"]["status"] != meta["status"]
            or index["process"]["latency_ms"] != meta["duration_ms"]
            or (collector == "exec-steps" and len(index) == 1 and meta["status"] == "ok")
            or any(
                n["parent_id"] is None
                or n["start_us"] + round(n["latency_ms"] * 1000) > round(meta["duration_ms"] * 1000)
                for key, n in index.items()
                if key != "process"
            )
            or (collector != "exec-steps" and len(index) != 1)
        ):
            raise TraceError("INVALID_PROCESS")
    graph = {k: parents(v) for k, v in index.items()}
    if any(parent not in index for pred in graph.values() for parent in pred):
        raise TraceError("MISSING_PARENT")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise TraceError("CYCLE") from exc
    return index
