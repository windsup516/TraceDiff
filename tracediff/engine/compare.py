"""Pure comparison API. Dependencies point inward; no file I/O or clock reads."""

from __future__ import annotations

from collections import Counter

from .diagnostics import diagnose
from .io_diff import diff_io, ignore_paths
from .latency import latency
from .measurement import check_timing
from .otel_alignment import align_otel
from .source_diff import incompatible_indexes, profile_reasons, source_changes
from .topology import merge_edges
from .validation import check_thresholds, parents, validate_run

STATES = ("unchanged", "changed", "added", "removed", "error", "unresolved")


def _node(a, b, config, comparable, alignment, uncertain, same_format):
    tentative = bool(alignment and alignment["method"] == "position")
    row = b or a
    time = latency(
        a and a["latency_ms"],
        b and b["latency_ms"],
        config["threshold_pct"],
        config["min_delta_ms"],
        comparable=comparable and not tentative,
    )
    io = diff_io(a, b, config["ignore"], aligned=not tentative)
    before, after = parents(a), parents(b)
    uncertain_parent = bool(uncertain.intersection(before) or uncertain.intersection(after))
    reasons = []
    if not b:
        reasons.append("node_removed")
    if not a:
        reasons.append("node_added")
    if b and b["status"] == "error":
        reasons.append("execution_error")
    if tentative:
        reasons.append("ambiguous_alignment")
    elif a and b:
        if a["status"] == "error" and b["status"] == "ok":
            reasons.append("recovered")
        if a["name"] != b["name"]:
            reasons.append("renamed")
        reasons.extend(profile_reasons(a, b, same_format))
        if set(before) - uncertain != set(after) - uncertain:
            reasons.append("parents_changed")
        if uncertain_parent:
            reasons.append("ambiguous_parent")
        for reason in ("input_changed", "output_changed"):
            if io[reason]:
                reasons.append(reason)
        if time["regressed"]:
            reasons.append("latency_regressed")
    incomplete = io["input_incomplete"] or io["output_incomplete"]
    if not b:
        status = "removed"
    elif b["status"] == "error":
        status = "error"
    elif not a:
        status = "added"
    elif tentative or reasons == ["ambiguous_parent"] or (incomplete and not reasons):
        status = "unresolved"
    else:
        status = "changed" if reasons else "unchanged"
    return {
        "node_id": row["node_id"],
        **({"alignment": alignment} if alignment else {}),
        "name": row["name"],
        "status": status,
        "exact_match": same_format
        and not (
            reasons
            or incomplete
            or io["ignored"]
            or any(n.get("capture_warnings") or n.get("process") for n in (a, b) if n)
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
    timing_check, warnings = check_timing((base, target))
    alignment = {}
    if base["meta"].get("origin") == target["meta"].get("origin") == "otlp":
        left, right, alignment = align_otel(left, right)
    uncertain = {k for k, v in alignment.items() if v["method"] == "position"}
    if uncertain:
        warnings.append("AMBIGUOUS_ALIGNMENT")
    comparable = timing_check["status"] != "incomparable"
    same_format = not incompatible_indexes(left, right)
    nodes = [
        _node(
            left.get(k), right.get(k), config, comparable, alignment.get(k), uncertain, same_format
        )
        for k in sorted(left.keys() | right.keys())
    ]
    edges = merge_edges(left, right)
    # Keep the actual edges for both side views. An ordinal reserved for
    # display cannot prove the identity of an endpoint (including a parent).
    for edge in edges:
        if edge["source"] in uncertain or edge["target"] in uncertain:
            edge["scored"] = False
    if not same_format:
        warnings.append("SOURCE_INDEX_MISMATCH")
        changes = []
    else:
        changes = source_changes(left, right)
    if any(e.get("alignment_limited") for e in changes):
        warnings.append("SOURCE_ALIGNMENT_LIMIT")
    a, b = base["meta"], target["meta"]
    overall = latency(
        a["duration_ms"], b["duration_ms"], threshold_pct, min_delta_ms, comparable=comparable
    )
    counts = Counter(n["status"] for n in nodes)
    summary = {
        "code_changes": len(changes),
        "ambiguous": len(uncertain),
        "unscored_edges": sum(not e.get("scored", True) for e in edges),
        "total_base_ms": a["duration_ms"],
        "total_target_ms": b["duration_ms"],
        **overall,
        **{s: counts[s] for s in STATES},
        "output_drifts": sum(n["io_diff"]["output_changed"] for n in nodes),
        "input_drifts": sum(n["io_diff"]["input_changed"] for n in nodes),
        "latency_regressions": sum(n["latency"]["regressed"] for n in nodes),
        "edges_added": sum(e["status"] == "added" and e.get("scored", True) for e in edges),
        "edges_removed": sum(e["status"] == "removed" and e.get("scored", True) for e in edges),
    }
    if any(not e["layout"] for e in edges):
        warnings.append("HISTORICAL_CYCLE")
    if any(n["io_diff"][key + "_truncated"] for n in nodes for key in ("input", "output")):
        warnings.append("OPS_TRUNCATED")
    if any(
        n.get("capture_warnings") or n.get("capture_gaps")
        for run in (left, right)
        for n in run.values()
    ):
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
        "timing_check": timing_check,
        "diagnostics": diagnose(nodes),
        "code_changes": changes,
    }
