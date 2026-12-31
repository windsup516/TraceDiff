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


def _edits(a, b, gaps, path=""):
    if path in gaps:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            part = key.replace("~", "~0").replace("/", "~1")
            yield from _edits(a.get(key, _MISSING), b.get(key, _MISSING), gaps, path + "/" + part)
    elif isinstance(a, list) and isinstance(b, list):
        for i in range(max(len(a), len(b))):
            yield from _edits(
                a[i] if i < len(a) else _MISSING,
                b[i] if i < len(b) else _MISSING,
                gaps,
                path + "/" + str(i),
            )
    elif a is _MISSING:
        yield {"op": "add", "path": path, "after": b}
    elif b is _MISSING:
        yield {"op": "remove", "path": path, "before": a}
    elif not _same_leaf(a, b):
        yield {"op": "replace", "path": path, "before": a, "after": b}


def _execution_scope(node):
    # A class/module frame has no business arguments or return. Older
    # profiler records did not have a scope; never infer this from an SDK ID.
    p = node.get("profile")
    return p is not None and (
        p.get("scope") in ("module", "class")
        or ("scope" not in p and node["node_id"] == p["file"] + "::<module>")
    )


def expects_field(node, field):
    """Exclude only structural frames and unrequested process streams from strict I/O."""
    if "process" in node:
        return field == "output" and node["process"]["stdout"] is not None
    return not _execution_scope(node)


def _gaps(node, field, multi, prefix):
    if "capture_gaps" not in node:
        # Old records shared warnings across inputs, outputs, tags and errors.
        # A marker string alone is not evidence that a capture was truncated.
        if {"TRUNCATED", "UNSUPPORTED_TYPE", "NON_STRING_KEY", "CYCLE", "REDACTED"}.intersection(
            node.get("capture_warnings", ())
        ):
            return {""}
        return set()
    paths = node["capture_gaps"].get(field, ())
    if multi and node.get("profile", {}).get("io_count") == 1:
        return {"/0" + p for p in paths}
    if multi and prefix:
        return {
            p
            for p in paths
            if not p or not isinstance(node[field], list) or int(p.split("/", 2)[1]) < prefix
        }
    return set(paths)


def diff_io(base: dict | None, target: dict | None, ignore: list[str], *, aligned=True) -> dict:
    ignored = set()
    filters = [p.split("/") for p in ignore]
    captured = (
        aligned
        and bool(base and target)
        and not any(
            _execution_scope(row) or "METADATA_ONLY" in row.get("capture_warnings", [])
            for row in (base, target)
        )
    )
    # A generator yield or unfinished frame has no observed return. Its
    # placeholder null is not a business value; its arguments remain useful.
    # A command observes neither stdin nor argv as business inputs. Do not
    # compare one side's decoded JSON with the other side's literal stdout.
    process = captured and ("process" in base or "process" in target)
    modes = [n.get("process", {}).get("stdout") for n in (base, target)] if process else []
    unlike = process and (modes[0] != modes[1] or ("process" in base) != ("process" in target))
    missing_return = (
        unlike
        or captured
        and any(
            {"GENERATOR_OUTPUT_OMITTED", "SUSPENDED"}.intersection(n.get("capture_warnings", ()))
            for n in (base, target)
        )
    )
    returned = (
        captured
        and not missing_return
        and (not process or modes[0] is not None)
        and base["status"] == target["status"] == "ok"
    )
    result = {}
    multi = captured and any(n.get("profile", {}).get("io_count", 0) > 1 for n in (base, target))
    # A missing tail beyond the recorded sample budget is not a removal.
    # Keep the original captures for inspection; score their shared prefix only.
    if captured and any("SAMPLED_IO" in n.get("capture_warnings", ()) for n in (base, target)):
        # A complete side with fewer calls has a real end, not a sample cut.
        counts = [
            n.get("profile", {}).get("io_count", 0)
            for n in (base, target)
            if "SAMPLED_IO" in n.get("capture_warnings", ())
        ]
        if min(counts) > 0:
            result["sample_prefix"] = min(counts)
    for field in ("input", "output"):
        ops = []
        paired = returned if field == "output" else captured and not process
        gaps = set()
        if paired:
            for row in (base, target):
                gaps.update(_gaps(row, field, multi, result.get("sample_prefix")))
        # A complete sibling can prove a difference, but it can't prove equality
        # of an incomplete payload. Never infer an output from an input gap.
        result["comparable" if field == "input" else "output_comparable"] = paired and not gaps
        result[field + "_incomplete"] = bool(gaps) or (field == "output" and missing_return)
        result[field + "_truncated"] = False
        if paired:
            left, right = base[field], target[field]
            if multi:
                if base.get("profile", {}).get("io_count") == 1:
                    left = [left]
                if target.get("profile", {}).get("io_count") == 1:
                    right = [right]
                if "sample_prefix" in result and isinstance(left, list) and isinstance(right, list):
                    left, right = left[: result["sample_prefix"]], right[: result["sample_prefix"]]
            for op in _edits(left, right, gaps):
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
