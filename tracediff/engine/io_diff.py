"""JSON-Pointer edits for inspection (not sequential JSON Patch operations)."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .validation import TraceError

_MISSING = object()
MAX_OPS = 5000


def ignore_paths(paths) -> list[str]:
    if not isinstance(paths, (tuple, list)) or len(paths) > 100:
        raise TraceError("INVALID_IGNORE")
    for p in paths:
        if (
            not isinstance(p, str)
            or len(p) > 1024
            or not re.fullmatch(r"/(?:input|output)(?:/(?:[^~]|~[01])*)?", p)
        ):
            raise TraceError("INVALID_IGNORE", "Use /input/... or /output/... JSON pointers")
    return sorted(set(paths))


def _lines(a: str, b: str) -> list[dict]:
    left, right = a.splitlines(keepends=True), b.splitlines(keepends=True)
    # Bound pathological difflib work on repetitive generated output.
    if len(left) * len(right) > 1_000_000:
        return [{"op": "replace", "base": [0, len(left)], "target": [0, len(right)]}]
    return [
        {"op": op, "base": [i, j], "target": [k, end]}
        for op, i, j, k, end in SequenceMatcher(None, left, right, autojunk=False).get_opcodes()
    ]


def _same_leaf(a, b) -> bool:
    if type(a) is not type(b) and not (type(a) in (int, float) and type(b) in (int, float)):
        return False
    return a == b


def _edits(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            part = key.replace("~", "~0").replace("/", "~1")
            yield from _edits(a.get(key, _MISSING), b.get(key, _MISSING), path + "/" + part)
    elif isinstance(a, list) and isinstance(b, list):
        for i in range(max(len(a), len(b))):
            yield from _edits(
                a[i] if i < len(a) else _MISSING,
                b[i] if i < len(b) else _MISSING,
                path + "/" + str(i),
            )
    elif a is _MISSING:
        yield {"op": "add", "path": path, "after": b}
    elif b is _MISSING:
        yield {"op": "remove", "path": path, "before": a}
    elif not _same_leaf(a, b):
        yield {"op": "replace", "path": path, "before": a, "after": b}


def diff_io(base: dict | None, target: dict | None, ignore: list[str]) -> dict:
    ignored = set()
    filters = [p.split("/") for p in ignore]
    comparable = bool(base and target) and not any(
        "METADATA_ONLY" in row.get("capture_warnings", []) for row in (base, target)
    )
    result = {"comparable": comparable}
    multi = comparable and any(n.get("profile", {}).get("io_count", 0) > 1 for n in (base, target))
    for field in ("input", "output"):
        ops = []
        paired = comparable
        if field == "output" and paired:
            paired = base["status"] == target["status"] == "ok"
        result[field + "_truncated"] = False
        if paired:
            left, right = base[field], target[field]
            if multi:
                if base.get("profile", {}).get("io_count") == 1:
                    left = [left]
                if target.get("profile", {}).get("io_count") == 1:
                    right = [right]
            for op in _edits(left, right):
                path = "/" + field + op["path"]
                parts = path.split("/")
                if any(
                    len(rule) <= len(parts)
                    and all(x == "*" or x == y for x, y in zip(rule, parts, strict=False))
                    for rule in filters
                ):
                    if len(ignored) < MAX_OPS:
                        ignored.add(path)
                    continue
                if len(ops) >= MAX_OPS:
                    result[field + "_truncated"] = True
                    break
                if isinstance(op.get("before"), str) and isinstance(op.get("after"), str):
                    op["lines"] = _lines(op["before"], op["after"])
                ops.append(op)
        result[field + "_ops"] = sorted(ops, key=lambda op: op["path"])
        result[field + "_changed"] = bool(ops)
    result["ignored"] = sorted(ignored)
    return result
