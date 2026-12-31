"""Distinguish source edits (even on cold branches) from changes in observed behavior."""

from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher

MAX_LINE_PAIRS = 1_000_000


def _edits(left, right):
    """Mirrored by frontend/src/sequence.ts, including the large-window policy."""
    old, new = [x[1] for x in left], [x[1] for x in right]
    before, after = [], []
    if len(old) == len(new) and Counter(old) == Counter(new):
        # A permutation has no canonical delete/insert direction. Include
        # every displaced slot (including definitions crossed by assignments).
        for x, y in zip(left, right, strict=True):
            if x[1] != y[1]:
                before.append(x)
                after.append(y)
        return before, after, False
    start, x, y = 0, len(old), len(new)
    if x * y > MAX_LINE_PAIRS:
        while start < min(x, y) and old[start] == new[start]:
            start += 1
        while min(x, y) > start and old[x - 1] == new[y - 1]:
            x -= 1
            y -= 1
    a, b = old[start:x], new[start:y]
    if not a or not b or len(a) * len(b) > MAX_LINE_PAIRS:
        # For a huge ambiguous window there is evidence of a source edit
        # but no reliable location for a missed-line verdict.
        return left[start:x], right[start:y], not set(a).isdisjoint(b)
    for op, i, j, k, end in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            before.extend(left[start + i : start + j])
            after.extend(right[start + k : start + end])
    return before, after, False


def _hits(node, lines, limited):
    """[] is no line hit; None means we have no line-level measurements."""
    if not node:
        return []
    if limited:
        return None
    profile = node.get("profile", {})
    if "hit_lines" in profile:
        observed = set(profile["hit_lines"])
        return [line[0] for line in lines if line[0] in observed]
    measured = profile.get("line_metrics", [])
    if not measured:
        return None
    observed = {row[0] for row in measured if row[1]}
    return [line[0] for line in lines if line[0] in observed]


def missed_lines(edit):
    """Only call an edited line missed when an event there was possible."""
    observed = set(edit["hit_after"] or ())
    unknown = set(edit.get("unknown_after", ()))
    return [n for n in edit["after_lines"] if n not in observed and n not in unknown]


def uncovered(edit):
    """A conservative signal about observations, not a branch coverage proof."""
    return edit["kind"] != "removed" and (
        not edit["executed_after"] or (edit["hit_after"] is not None and bool(missed_lines(edit)))
    )


def incompatible_indexes(left, right):
    # v0.2 put headers inside functions. v0.3 scoped definitions but lost
    # logical joins. Neither fingerprint can be converted without source.
    return (
        len(
            {
                ("scope" in symbol, row.get("source_format"))
                for index in (left, right)
                for row in index.values()
                for symbol in row.get("source_index", ())
            }
        )
        > 1
    )


def profile_reasons(a, b, same_format):
    left, right = a.get("profile"), b.get("profile")
    if not left or not right:
        return []
    result = []
    if (
        same_format
        and ("scope" in left) == ("scope" in right)
        and left["code_hash"] != right["code_hash"]
    ):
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
        prev, cur, limited = _edits(old_lines, new_lines)
        record = after or before
        metadata = {"alignment_limited": True} if limited else {}
        for side, symbol, changed in (("before", before, prev), ("after", after, cur)):
            nos = {row[0] for row in changed}
            marks = [b for b in (symbol or {}).get("bindings", ()) if b[0] in nos]
            if marks:
                metadata["bindings_" + side] = marks
            node = (left if side == "before" else right).get(key, {})
            unknown = nos.intersection(node.get("profile", {}).get("unobservable_lines", ()))
            if unknown:
                metadata["unknown_" + side] = sorted(unknown)
        result.append(
            {
                "node_id": key,
                **metadata,
                "name": record["name"],
                "file": record["file"],
                "kind": "added" if not before else "removed" if not after else "edited",
                "executed_before": key in left,
                "executed_after": key in right,
                "hit_before": _hits(left.get(key), prev, limited),
                "hit_after": _hits(right.get(key), cur, limited),
                "before_lines": [x[0] for x in prev],
                "after_lines": [x[0] for x in cur],
                "before_text": [x[2] for x in prev if len(x) > 2],
                "after_text": [x[2] for x in cur if len(x) > 2],
            }
        )
    return result
