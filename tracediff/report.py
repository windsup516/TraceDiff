"""CI gates share the same flags as the dashboard. Human formats omit raw payloads."""

from __future__ import annotations

import re

from .engine import TraceError
from .engine.io_diff import expects_field
from .engine.source_diff import uncovered
from .engine.validation import check_ms


def gate(result, fail_on="", max_total_ms=None):
    requested = {v.strip() for v in fail_on.split(",") if v.strip()}
    incomparable = result["timing_check"]["status"] == "incomparable"
    skipped = set()
    unverified = {}
    if "summary" in result:
        relative = {"latency", "total"}
        s = result["summary"]
        paired = [
            n
            for n in result["nodes"]
            if n["base"] and n["target"] and n.get("alignment", {}).get("method") != "position"
        ]
        if not paired:
            skipped.add("latency")
        # A complete helper cannot vouch for an incomplete business value.
        # Modules / classes have no business return and contribute neither.
        for field, flag in (("input", "comparable"), ("output", "output_comparable")):
            if field not in requested:
                continue
            gaps = [
                n["node_id"]
                for n in result["nodes"]
                if n["base"]
                and n["target"]
                and not n["io_diff"][flag]
                and (expects_field(n["base"], field) or expects_field(n["target"], field))
            ]
            if gaps:
                unverified[field] = {"count": len(gaps), "nodes": gaps[:40]}
            if gaps or s["ambiguous"] or not any(n["io_diff"][flag] for n in paired):
                skipped.add(field)
        if "SOURCE_INDEX_MISMATCH" in result["warnings"] or not all(
            any(n[side] and n[side].get("source_index") for n in result["nodes"])
            for side in ("base", "target")
        ):
            skipped.update({"code", "uncovered"})
        elif any(
            edit["executed_after"]
            and edit["after_lines"]
            and (edit["hit_after"] is None or edit.get("unknown_after"))
            for edit in result["code_changes"]
        ):
            skipped.add("uncovered")
        if s["unscored_edges"]:
            skipped.add("topology")
        facts = {
            "ambiguous": s["ambiguous"],
            "error": bool(s["error"] or result["target_run"]["status"] == "error"),
            "input": s["input_drifts"],
            "output": s["output_drifts"],
            "code": s["code_changes"],
            "uncovered": any(uncovered(edit) for edit in result["code_changes"]),
            "latency": s["latency_regressions"],
            "total": s["regressed"],
            "removed": s["removed"],
            "topology": (
                s["edges_added"]
                or s["edges_removed"]
                or any(not n["target"] or not n["base"] for n in result["nodes"])
            ),
            "warning": result["warnings"],
        }
    else:
        relative = {"regression", "watch"}
        rows = [result["overall"], *result["nodes"]]
        facts = {
            status: any(n["signal"] == status for n in rows)
            for status in ("regression", "watch", "insufficient")
        }
        facts["error"] = any(n["target"]["errors"] for n in rows)
        if not any(n["signal"] in ("stable", "regression", "watch") for n in rows):
            skipped.update(relative)
    if incomparable:
        skipped.update(relative)
    facts["incomparable"] = incomparable
    # A definite failure always takes precedence over missing evidence.
    skipped = {rule for rule in requested & skipped if not facts[rule]}
    facts["skipped"] = bool(skipped)
    if requested - facts.keys():
        raise TraceError("INVALID_GATE", "Use --fail-on with: " + ", ".join(sorted(facts)))
    failed = sorted(rule for rule in requested if facts[rule])
    if max_total_ms is not None:
        check_ms(max_total_ms, "INVALID_BUDGET")
        if result["summary"]["total_target_ms"] > max_total_ms:
            failed.append("max_total_ms")
    return {
        "failed": failed,
        "enabled": sorted(requested),
        "max_total_ms": max_total_ms,
        "skipped": sorted(skipped),
        **({"unverified_io": unverified} if unverified else {}),
    }


def io_hints(policy):
    """Show the action point without leaking a field path or captured value."""
    for field, missing in policy.get("unverified_io", {}).items():
        names = ", ".join(_safe(n) for n in missing["nodes"][:5])
        extra = missing["count"] - 5
        yield f"Unverified {field}: {names}" + (f" (+{extra} more)" if extra > 0 else "")


def timing_notice(result):
    check = result["timing_check"]
    if check["status"] == "unverified":
        if any(
            result.get(k, {}).get("measurement", {}).get("collector", "").startswith("exec")
            for k in ("base_run", "target_run")
        ):
            return "Timing environment unverified: command time includes startup; the child runtime is not recorded."
        return "Timing environment unverified: target runtime metadata not available."
    if check["status"] != "incomparable":
        return ""
    fields = ", ".join(check["differences"]) or "incomplete measurement metadata"
    return f"Relative timing skipped ({fields}). Rerun the same case with matching options and Python environment."


def _safe(label):
    return re.sub(r"[\\|<>@&\x60\[\]()!*]", lambda m: f"&#{ord(m.group(0))};", str(label))


def _num(n):
    return "—" if n is None else f"{n:g}"


def _pct(n):
    return "—" if n is None else f"{n:+.2f}%"


def _table(columns, rows, markdown):
    lines = [columns, *rows]
    if markdown:
        lines.insert(1, ["---"] * len(columns))
        return "\n".join("| " + " | ".join(_safe(s) for s in row) + " |" for row in lines)
    widths = [max(len(row[i]) for row in lines) for i in range(len(columns))]
    return "\n".join(
        "  ".join(v.ljust(w) for v, w in zip(row, widths, strict=True)).rstrip() for row in lines
    )


def report(result, markdown=False):
    text = []
    if "summary" in result:
        s = result["summary"]
        a, b = result["base_run"], result["target_run"]
        text.append(f"TraceDiff · {_safe(a['version'])} → {_safe(b['version'])}")
        text.append(
            f"Wall time: {_num(s['total_base_ms'])} → {_num(s['total_target_ms'])} ms "
            f"({_pct(s['delta_pct'])}) · {s['changed']} changed · {s['added']} added · "
            f"{s['removed']} removed · {s['error']} errors"
        )
        d = result["diagnostics"]
        if d["same_input_drift"]:
            text.append(
                "Same recorded input, different output: "
                + ", ".join(_safe(v) for v in d["same_input_drift"])
            )
        if result["code_changes"]:
            edits = []
            for edit in result["code_changes"]:
                lines = edit["after_lines"] or edit["before_lines"]
                where = edit["file"] + (":" + ",".join(map(str, lines[:20])) if lines else "")
                observed = (
                    "removed"
                    if edit["kind"] == "removed"
                    else "not called"
                    if not edit["executed_after"]
                    else "no line hit"
                    if uncovered(edit) and not edit["hit_after"]
                    else "called"
                    if not edit["hit_after"]
                    else f"{len(edit['hit_after'])}/{len(edit['after_lines'])} lines hit"
                )
                if edit.get("unknown_after"):
                    observed = (
                        observed + "; " if uncovered(edit) else ""
                    ) + "line evidence incomplete"
                marks = edit.get("bindings_after") or edit.get("bindings_before") or []
                label = edit["name"]
                if marks:
                    label += " · " + ", ".join(
                        dict.fromkeys(f"{kind}: {name}" for _, kind, name in marks[:3])
                    )
                edits.append([label, where, edit["kind"], observed])
            text.append(_table(["Code", "Location", "Edit", "Target"], edits, markdown))
        cols = ["Node ID", "Status", "Base ms", "Target ms", "Δ ms", "Δ %", "Reason"]
        rows = [
            [
                n["node_id"],
                n["status"],
                _num(n["base"] and n["base"]["latency_ms"]),
                _num(n["target"] and n["target"]["latency_ms"]),
                _num(n["latency"]["delta_ms"]),
                _pct(n["latency"]["delta_pct"]),
                ", ".join(n["reasons"]),
            ]
            for n in result["nodes"]
        ]
        if any("alignment" in n for n in result["nodes"]):
            cols.append("Match by")
            for row, node in zip(rows, result["nodes"], strict=True):
                row.append(node.get("alignment", {}).get("method", "—"))
        if any((n["target"] or n["base"]).get("profile") for n in result["nodes"]):
            cols.extend(["Calls (B/T)", "Self ms (B/T)"])
            for row, node in zip(rows, result["nodes"], strict=True):
                for field in ("calls", "self_ms"):
                    row.append(
                        " / ".join(
                            _num((node[side] or {}).get("profile", {}).get(field))
                            for side in ("base", "target")
                        )
                    )
    else:
        text.append(
            "TraceDiff · "
            + _safe(result["base_version"])
            + " → "
            + _safe(result["target_version"])
            + " / "
            + _safe(result["case_id"])
        )
        cols = [
            "Node ID",
            "n (B/T)",
            "P50 ms (B/T)",
            "P95 ms (B/T)",
            "Δ P95",
            "Errors (B/T)",
            "Signal",
        ]
        rows = []
        for n in [result["overall"], *result["nodes"]]:
            both = {k: _num(n["base"][k]) + " / " + _num(n["target"][k]) for k in n["base"]}
            rows.append(
                [
                    n.get("node_id", "Total"),
                    both["n"],
                    both["p50"],
                    both["p95"],
                    _pct(n["p95"]["delta_pct"]),
                    both["errors"],
                    n["signal"],
                ]
            )
    if "SOURCE_INDEX_MISMATCH" in result["warnings"]:
        text.append(
            "Different source index formats. Recapture both versions before checking code or line hits."
        )
    if "AMBIGUOUS_ALIGNMENT" in result["warnings"]:
        text.append(
            "Position-only matches: I/O, node timing and incident edges not scored. "
            "Supply stable tracediff.node_id attributes."
        )
    if "summary" in result and any(
        "SAMPLED_IO" in row.get("capture_warnings", ())
        for n in result["nodes"]
        for row in (n["base"], n["target"])
        if row
    ):
        text.append(
            "Sampled I/O only: later calls may differ. Increase --io-limit on both runs or isolate the case."
        )
    if "summary" in result and any(
        n["io_diff"]["input_incomplete"] or n["io_diff"]["output_incomplete"]
        for n in result["nodes"]
    ):
        text.append(
            "Incomplete I/O: missing values are not scored. Check the capture limits or "
            "record the materialized result of an iterator."
        )
    if message := timing_notice(result):
        text.append(message)
    if result["warnings"]:
        text.append("Warnings: " + ", ".join(result["warnings"]))
    text.append(_table(cols, rows, markdown))
    policy = result["gate"]
    text.extend(io_hints(policy))
    if policy["enabled"] or policy["max_total_ms"] is not None:
        status = "FAILED · " + ", ".join(policy["failed"]) if policy["failed"] else "PASS"
        if policy["skipped"]:
            if not policy["failed"]:
                status = (
                    ""
                    if policy["skipped"] == policy["enabled"] and policy["max_total_ms"] is None
                    else "PARTIAL"
                )
            status = (
                (status + " · " if status else "") + "SKIPPED · " + ", ".join(policy["skipped"])
            )
        text.append("Gate: " + status)
    return ("## " if markdown else "") + ("\n\n" if markdown else "\n").join(text)
