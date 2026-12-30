"""Distinguish source edits (even on cold branches) from changes in observed behavior."""

from __future__ import annotations

from difflib import SequenceMatcher


def _hits(node, lines):
    """[] is no line hit; None means we have no line-level measurements."""
    if not node:
        return []
    measured = node.get("profile", {}).get("line_metrics", [])
    if not measured:
        return None
    observed = {row[0] for row in measured if row[1]}
    return [line[0] for line in lines if line[0] in observed]


def uncovered(edit):
    """A conservative signal about observations, not a branch coverage proof."""
    return edit["kind"] != "removed" and (
        not edit["executed_after"]
        or (edit["hit_after"] is not None and len(edit["hit_after"]) < len(edit["after_lines"]))
    )


def profile_reasons(a, b):
    left, right = a.get("profile"), b.get("profile")
    if not left or not right:
        return []
    result = []
    if left["code_hash"] != right["code_hash"]:
        result.append("code_changed")
    if left["calls"] != right["calls"]:
        result.append("calls_changed")
    return result


def source_changes(left, right):
    def manifest(index):
        return {s["id"]: s for row in index.values() for s in row.get("source_index", [])}

    a, b = manifest(left), manifest(right)
    if not a or not b:
        return []
    result = []
    for key in sorted(a.keys() | b.keys()):
        before, after = a.get(key), b.get(key)
        if before and after and before["hash"] == after["hash"]:
            continue
        old_lines = (before or {}).get("lines", [])
        new_lines = (after or {}).get("lines", [])
        matcher = SequenceMatcher(None, [x[1] for x in old_lines], [x[1] for x in new_lines])
        prev, cur = [], []
        for op, i, j, k, end in matcher.get_opcodes():
            if op != "equal":
                prev.extend(old_lines[i:j])
                cur.extend(new_lines[k:end])
        record = after or before
        result.append(
            {
                "node_id": key,
                "name": record["name"],
                "file": record["file"],
                "kind": "added" if not before else "removed" if not after else "edited",
                "executed_before": key in left,
                "executed_after": key in right,
                "hit_before": _hits(left.get(key), prev),
                "hit_after": _hits(right.get(key), cur),
                "before_lines": [x[0] for x in prev],
                "after_lines": [x[0] for x in cur],
                "before_text": [x[2] for x in prev if len(x) > 2],
                "after_text": [x[2] for x in cur if len(x) > 2],
            }
        )
    return result
