"""Evidence, not causal inference. Only compare actually recorded, unmasked inputs."""

from __future__ import annotations


def _masked(value):
    if isinstance(value, dict):
        return any(_masked(v) for v in value.values())
    if isinstance(value, list):
        return any(_masked(v) for v in value)
    return isinstance(value, str) and "[REDACTED]" in value


def diagnose(nodes):
    ordered = sorted(nodes, key=lambda n: ((n["target"] or n["base"])["start_us"], n["node_id"]))
    outputs = {n["node_id"] for n in ordered if n["io_diff"]["output_changed"]}
    result = {
        "same_input_drift": [],
        "upstream_drift": [],
        "errors": [],
        "slowest_regression": None,
    }
    worst = 0
    for node in ordered:
        key = node["node_id"]
        if node["status"] == "error":
            result["errors"].append(key)
        time = node["latency"]
        if time["regressed"] and time["delta_ms"] > worst:
            result["slowest_regression"] = key
            worst = time["delta_ms"]
        if key not in outputs:
            continue
        io = node["io_diff"]
        if io["input_changed"]:
            related = sorted(outputs.intersection(node["topology"]["parents_after"]))
            if related:
                result["upstream_drift"].append({"node_id": key, "parents": related})
        elif (
            io["comparable"]
            and not any(p == "/input" or p.startswith("/input/") for p in io["ignored"])
            and all(
                not row.get("capture_warnings")
                and row["input"] is not None
                and not _masked(row["input"])
                for row in (node["base"], node["target"])
            )
        ):
            result["same_input_drift"].append(key)
    return result
