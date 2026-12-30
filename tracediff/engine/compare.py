"""Pure comparison API. Dependencies point inward; no file I/O or clock reads."""

from __future__ import annotations

from collections import Counter

from .diagnostics import diagnose
from .io_diff import diff_io, ignore_paths
from .latency import latency
from .source_diff import profile_reasons, source_changes
from .topology import merge_edges
from .validation import check_thresholds, parents, validate_run

STATES = ("unchanged", "changed", "added", "removed", "error")


def _node(a, b, config):
    row = b or a
    time = latency(
        a and a["latency_ms"],
        b and b["latency_ms"],
        config["threshold_pct"],
        config["min_delta_ms"],
    )
    io = diff_io(a, b, config["ignore"])
    before, after = parents(a), parents(b)
    reasons = []
    if not b:
        reasons.append("node_removed")
    if not a:
        reasons.append("node_added")
    if b and b["status"] == "error":
        reasons.append("execution_error")
    if a and b:
        if a["status"] == "error" and b["status"] == "ok":
            reasons.append("recovered")
        if a["name"] != b["name"]:
            reasons.append("renamed")
        reasons.extend(profile_reasons(a, b))
        if before != after:
            reasons.append("parents_changed")
        for reason in ("input_changed", "output_changed"):
            if io[reason]:
                reasons.append(reason)
        if time["regressed"]:
            reasons.append("latency_regressed")
    if not b:
        status = "removed"
    elif b["status"] == "error":
        status = "error"
    elif not a:
        status = "added"
    else:
        status = "changed" if reasons else "unchanged"
    return {
        "node_id": row["node_id"],
        "name": row["name"],
        "status": status,
        "exact_match": not (
            reasons or io["ignored"] or any(n.get("capture_warnings") for n in (a, b) if n)
        )
        and time["trend"] == "equal",
        "reasons": reasons,
        "base": a,
        "target": b,
        "latency": time,
        "io_diff": io,
        "topology": {"parents_before": before, "parents_after": after},
    }


def compare(
    base: dict,
    target: dict,
    *,
    threshold_pct: float = 20,
    min_delta_ms: float = 0,
    ignore: list[str] | tuple[str, ...] = (),
) -> dict:
    """Compare validated runs by stable node_id. Original I/O stays available for inspection."""
    check_thresholds(threshold_pct, min_delta_ms)
    config = {
        "threshold_pct": threshold_pct,
        "min_delta_ms": min_delta_ms,
        "ignore": ignore_paths(ignore),
    }
    left, right = validate_run(base), validate_run(target)
    nodes = [_node(left.get(k), right.get(k), config) for k in sorted(left.keys() | right.keys())]
    edges = merge_edges(left, right)
    changes = source_changes(left, right)
    a, b = base["meta"], target["meta"]
    overall = latency(a["duration_ms"], b["duration_ms"], threshold_pct, min_delta_ms)
    counts = Counter(n["status"] for n in nodes)
    summary = {
        "code_changes": len(changes),
        "total_base_ms": a["duration_ms"],
        "total_target_ms": b["duration_ms"],
        **overall,
        **{s: counts[s] for s in STATES},
        "output_drifts": sum(n["io_diff"]["output_changed"] for n in nodes),
        "input_drifts": sum(n["io_diff"]["input_changed"] for n in nodes),
        "latency_regressions": sum(n["latency"]["regressed"] for n in nodes),
        "edges_added": sum(e["status"] == "added" for e in edges),
        "edges_removed": sum(e["status"] == "removed" for e in edges),
    }
    warnings = []
    if a["case_id"] != b["case_id"]:
        warnings.append("CASE_MISMATCH")
    if any(not e["layout"] for e in edges):
        warnings.append("HISTORICAL_CYCLE")
    if any(n["io_diff"][key + "_truncated"] for n in nodes for key in ("input", "output")):
        warnings.append("OPS_TRUNCATED")
    if any(n.get("capture_warnings") for run in (left, right) for n in run.values()):
        warnings.append("LIMITED_CAPTURE")
    if b["status"] == "error":
        warnings.append("TARGET_RUN_FAILED")
    return {
        "schema_version": 1,
        "base_run": a,
        "target_run": b,
        "config": config,
        "summary": summary,
        "nodes": nodes,
        "edges": edges,
        "warnings": warnings,
        "diagnostics": diagnose(nodes),
        "code_changes": changes,
    }
