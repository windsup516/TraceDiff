"""CI gates share the same flags as the dashboard. Human formats omit raw payloads."""

from __future__ import annotations

import re

from .engine import TraceError
from .engine.source_diff import uncovered
from .engine.validation import check_ms


def gate(result, fail_on="", max_total_ms=None):
    requested = {v.strip() for v in fail_on.split(",") if v.strip()}
    if "summary" in result:
        s = result["summary"]
        facts = {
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
        rows = [result["overall"], *result["nodes"]]
        facts = {
            status: any(n["signal"] == status for n in rows)
            for status in ("regression", "watch", "insufficient")
        }
        facts["error"] = any(n["target"]["errors"] for n in rows)
    if requested - facts.keys():
        raise TraceError("INVALID_GATE", "Use --fail-on with: " + ", ".join(sorted(facts)))
    failed = sorted(rule for rule in requested if facts[rule])
    if max_total_ms is not None:
        check_ms(max_total_ms, "INVALID_BUDGET")
        if result["summary"]["total_target_ms"] > max_total_ms:
            failed.append("max_total_ms")
    return {"failed": failed, "enabled": sorted(requested), "max_total_ms": max_total_ms}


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
        if result["warnings"]:
            text.append("Warnings: " + ", ".join(result["warnings"]))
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
                edits.append([edit["name"], where, edit["kind"], observed])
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
    text.append(_table(cols, rows, markdown))
    policy = result["gate"]
    if policy["enabled"] or policy["max_total_ms"] is not None:
        text.append(
            "Gate: " + ("FAILED · " + ", ".join(policy["failed"]) if policy["failed"] else "PASS")
        )
    return ("## " if markdown else "") + ("\n\n" if markdown else "\n").join(text)
