"""Compare the latest completed run per case, emitting a small, payload-free CI summary."""

from __future__ import annotations

from .engine import TraceError, compare
from .engine.io_diff import ignore_paths
from .engine.validation import check_ms, check_thresholds
from .report import _safe, _table, gate, io_hints

DEFAULT_SUITE_GATE = "missing,error,output,warning"


def suite(
    store,
    base,
    target,
    *,
    fail_on=DEFAULT_SUITE_GATE,
    max_total_ms=None,
    threshold_pct=20,
    min_delta_ms=0,
    ignore=(),
):
    check_thresholds(threshold_pct, min_delta_ms)
    ignore = ignore_paths(ignore)
    if max_total_ms is not None:
        check_ms(max_total_ms, "INVALID_BUDGET")
    if store.issues:
        raise TraceError("CATALOG_ISSUES", "Fix invalid or duplicate traces before running a suite")
    if base == target:
        raise TraceError("SAME_VERSION")
    requested = {v.strip() for v in fail_on.split(",") if v.strip()}
    allowed = {
        "missing",
        "new",
        "error",
        "input",
        "output",
        "code",
        "uncovered",
        "latency",
        "total",
        "topology",
        "removed",
        "warning",
        "incomparable",
        "ambiguous",
        "skipped",
    }
    if requested - allowed:
        raise TraceError("INVALID_GATE", "Expected: " + ", ".join(sorted(allowed)))
    paired_rules = ",".join(sorted(requested - {"new", "missing"}))
    index = {base: {}, target: {}}
    for meta in store.rows:  # Descending UTC time, then descending run ID.
        if meta["version"] in index:
            index[meta["version"]].setdefault(meta["case_id"], meta["run_id"])
    a, b = index[base], index[target]
    if not a or not b:
        raise TraceError("NO_SAMPLES", "Both versions must have completed runs")
    if not a.keys() & b.keys():
        raise TraceError("NO_MATCHING_CASES")
    rows = []
    for case in sorted(a.keys() | b.keys()):
        row = {"case_id": case, "base_id": a.get(case), "target_id": b.get(case)}
        if case not in a or case not in b:
            state = "new" if case in b else "missing"
            # Even unmatched selected files must validate; never silently pass corrupt input.
            single = store.get(b[case] if case in b else a[case])
            failed = [state] if state in requested else []
            if state == "new":
                if "error" in requested and (
                    single["meta"]["status"] == "error"
                    or any(n["status"] == "error" for n in single["nodes"])
                ):
                    failed.append("error")
                if max_total_ms is not None and single["meta"]["duration_ms"] > max_total_ms:
                    failed.append("max_total_ms")
            row.update(state=state, failed=failed)
        else:
            result = compare(
                store.get(a[case]),
                store.get(b[case]),
                threshold_pct=threshold_pct,
                min_delta_ms=min_delta_ms,
                ignore=ignore,
            )
            policy = gate(result, paired_rules, max_total_ms)
            failed = policy["failed"]
            if "unverified_io" in policy:
                row["unverified_io"] = policy["unverified_io"]
            skipped_all = (
                policy["skipped"] == policy["enabled"]
                and bool(policy["skipped"])
                and max_total_ms is None
            )
            row.update(
                state="fail"
                if failed
                else "skipped"
                if skipped_all
                else "partial"
                if policy["skipped"]
                else "pass",
                failed=failed,
                summary=result["summary"],
                skipped=policy["skipped"],
                timing_check=result["timing_check"],
                warnings=result["warnings"],
                diagnostics=result["diagnostics"],
                changes=[
                    {"node_id": n["node_id"], "reasons": n["reasons"]}
                    for n in result["nodes"]
                    if n["reasons"]
                ],
            )
        rows.append(row)
    return {
        "base_version": base,
        "target_version": target,
        "cases": rows,
        "failed": [r["case_id"] for r in rows if r["failed"]],
        "fail_on": sorted(requested),
        "threshold_pct": threshold_pct,
        "min_delta_ms": min_delta_ms,
        "max_total_ms": max_total_ms,
        "ignore_count": len(ignore),
    }


def format_suite(result, markdown=False):
    title = f"TraceDiff · {_safe(result['base_version'])} → {_safe(result['target_version'])}"
    rows = []
    notes = []
    for case in result["cases"]:
        if case.get("timing_check", {}).get("status") == "incomparable":
            notes.append(
                _safe(case["case_id"])
                + ": relative timing skipped · "
                + ", ".join(case["warnings"])
            )
        if "AMBIGUOUS_ALIGNMENT" in case.get("warnings", []):
            notes.append(
                _safe(case["case_id"])
                + ": ambiguous matches; some I/O, node timings and incident edges not scored"
            )
        if case.get("skipped"):
            notes.append(
                _safe(case["case_id"]) + ": skipped checks · " + ", ".join(case["skipped"])
            )
        diag = case.get("diagnostics", {})
        notes.extend(_safe(case["case_id"]) + ": " + hint for hint in io_hints(case))
        leads = diag.get("errors") or diag.get("same_input_drift") or []
        if not leads and diag.get("slowest_regression"):
            leads = [diag["slowest_regression"]]
        rows.append(
            [
                case["case_id"],
                case["state"],
                ", ".join(case["failed"]) or "—",
                ", ".join(leads) or "—",
            ]
        )
    table = _table(["Case", "State", "Failed checks", "Inspect first"], rows, markdown)
    summary = f"{len(result['cases'])} cases · {len(result['failed'])} failed"
    return ("## " if markdown else "") + ("\n\n" if markdown else "\n").join(
        [title, table, *notes, summary]
    )
