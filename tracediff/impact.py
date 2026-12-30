"""Bounded execution evidence for coding agents and PR checks, not an LLM verdict."""

from .engine.source_diff import missed_lines, uncovered

LIMIT = 40


def _observation(edit):
    if edit["kind"] == "removed":
        return "removed", None
    if not edit["executed_after"]:
        return "not_called", edit["after_lines"]
    if not edit["after_lines"]:
        return "no_target_lines", None
    if edit["hit_after"] is None:
        return "unknown", None
    hit = set(edit["hit_after"])
    missed = missed_lines(edit)
    if not missed and edit.get("unknown_after"):
        return "unknown", None
    if not missed:
        return "hit", []
    return ("partial" if hit else "not_hit"), missed


def _edit(edit):
    observation, missed = _observation(edit)
    lines = edit["after_lines"] or edit["before_lines"]
    return {
        "node_id": edit["node_id"],
        "kind": edit["kind"],
        "location": edit["file"] + (f":{lines[0]}" if lines else ""),
        "observation": observation,
        "missed_lines": missed[:LIMIT] if missed is not None else None,
        "missed_count": len(missed) if missed is not None else None,
        **(
            {
                "unknown_lines": edit["unknown_after"][:LIMIT],
                "unknown_count": len(edit["unknown_after"]),
            }
            if edit.get("unknown_after")
            else {}
        ),
    }


def impact(result):
    """Whitelist evidence. Never serialize raw nodes, I/O paths, snippets or error text."""
    edits = sorted(result["code_changes"], key=lambda c: (not uncovered(c), c["node_id"]))
    drift = set(result["diagnostics"]["same_input_drift"])
    findings = []
    not_scored = no_output = 0
    sampled = []
    for n in result["nodes"]:
        if n["base"] and n["target"]:
            not_scored += int(not n["io_diff"]["comparable"])
            no_output += int(not n["io_diff"]["output_comparable"])
        if any(
            "SAMPLED_IO" in row.get("capture_warnings", [])
            for row in (n["base"], n["target"])
            if row
        ):
            coverage = {"node_id": n["node_id"]}
            for side in ("base", "target"):
                profile = (n[side] or {}).get("profile")
                coverage[side] = [profile["io_count"], profile["calls"]] if profile else None
            sampled.append(coverage)
        if not n["reasons"] or n["reasons"] == ["code_changed"]:
            continue
        finding = {"node_id": n["node_id"], "reasons": n["reasons"]}
        if n["node_id"] in drift:
            finding["same_recorded_input"] = True
        if n["latency"]["regressed"]:
            finding["delta_ms"] = n["latency"]["delta_ms"]
            finding["delta_pct"] = n["latency"]["delta_pct"]
        findings.append(finding)

    # Prefer failures and directly edited drifts over their callers; never claim causality.
    def priority(f):
        reasons = f["reasons"]
        return (
            "execution_error" not in reasons,
            "output_changed" not in reasons,
            "code_changed" not in reasons,
            "latency_regressed" not in reasons,
            f["node_id"],
        )

    findings.sort(key=priority)
    return {
        "schema_version": 1,
        "format": "impact",
        "base": result["base_run"]["version"],
        "target": result["target_run"]["version"],
        "summary": result["summary"],
        "timing_check": result["timing_check"],
        "not_scored": {"io": not_scored, "output": no_output},
        "sampled_io_nodes": len(sampled),
        "sampled_io": sampled[:LIMIT],
        "warnings": result["warnings"],
        "gate": result["gate"],
        "edits": [_edit(e) for e in edits[:LIMIT]],
        "findings": findings[:LIMIT],
        "omitted": {"edits": max(0, len(edits) - LIMIT), "findings": max(0, len(findings) - LIMIT)},
    }
