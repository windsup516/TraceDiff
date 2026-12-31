"""Descriptive sample statistics. No distribution assumptions or significance claims."""

from __future__ import annotations

from collections import defaultdict

from .latency import latency
from .measurement import check_timing
from .validation import TraceError, check_thresholds, validate_run


def _stats(rows, field):
    ordered = sorted(n[field] for n in rows)
    count = len(rows)

    def rank(p):
        return ordered[(count * p + 99) // 100 - 1] if count else None

    return {
        "n": count,
        "p50": rank(50),
        "p95": rank(95),
        "errors": sum(n["status"] == "error" for n in rows),
    }


def _metric(left, right, field, threshold, floor, minimum, comparable):
    base = _stats(left, field)
    target = _stats(right, field)
    p50, p95 = (
        latency(base[x], target[x], threshold, floor, comparable=comparable) for x in ("p50", "p95")
    )
    if not left or not right:
        signal = "added" if right else "removed"
    elif not comparable:
        signal = "incomparable"
    elif min(len(left), len(right)) < minimum:
        signal = "insufficient"
    elif p50["regressed"] and p95["regressed"]:
        signal = "regression"
    elif p50["regressed"] or p95["regressed"]:
        signal = "watch"
    else:
        signal = "stable"
    return {"base": base, "target": target, "p50": p50, "p95": p95, "signal": signal}


def trends(
    base: list[dict],
    target: list[dict],
    *,
    threshold_pct: float = 20,
    min_delta_ms: float = 0,
    min_samples: int = 5,
) -> dict:
    """Compare cohorts from the same case. Only actual observations enter each node's n."""
    check_thresholds(threshold_pct, min_delta_ms)
    if type(min_samples) is not int or min_samples < 2:
        raise TraceError("INVALID_MIN_SAMPLES")
    if not base or not target:
        raise TraceError("NO_SAMPLES")
    a, b = defaultdict(list), defaultdict(list)
    names = {}
    cases = set()
    observed = set()
    for runs, out in ((base, a), (target, b)):
        versions = set()
        ids = set()
        for run in runs:
            index = validate_run(run)
            # A cohort has no pair-specific remapping. Never aggregate OTLP
            # ordinals as if they identify the same request in every sample.
            if run["meta"].get("origin") == "otlp" and any("otel_key" in n for n in index.values()):
                raise TraceError(
                    "UNSTABLE_OTLP_IDS",
                    "OTLP trends require explicit tracediff.node_id on every span. "
                    "Use the pair comparison for generated identifiers.",
                )
            versions.add(run["meta"]["version"])
            cases.add(run["meta"]["case_id"])
            ids.add(run["meta"]["run_id"])
            for k, n in index.items():
                out[k].append(n)
                names[k] = n["name"]
        if len(versions) != 1:
            raise TraceError("MIXED_VERSION")
        if len(ids) != len(runs):
            raise TraceError("DUPLICATE_RUN_ID")
        observed.update(ids)
    if len(cases) != 1:
        raise TraceError("CASE_MISMATCH")
    if base[0]["meta"]["version"] == target[0]["meta"]["version"]:
        raise TraceError("SAME_VERSION", "Select two different versions of the same case")
    if len(observed) != len(base) + len(target):
        raise TraceError("DUPLICATE_RUN_ID", "The two versions share a run ID")
    timing_check, warnings = check_timing([*base, *target])
    args = (threshold_pct, min_delta_ms, min_samples, timing_check["status"] != "incomparable")
    overall = _metric([r["meta"] for r in base], [r["meta"] for r in target], "duration_ms", *args)
    nodes = [
        {"node_id": k, "name": names[k], **_metric(a[k], b[k], "latency_ms", *args)}
        for k in sorted(names)
    ]
    return {
        "case_id": cases.pop(),
        "base_version": base[0]["meta"]["version"],
        "target_version": target[0]["meta"]["version"],
        "min_samples": min_samples,
        "threshold_pct": threshold_pct,
        "min_delta_ms": min_delta_ms,
        "timing_check": timing_check,
        "warnings": warnings,
        "overall": overall,
        "nodes": nodes,
    }
