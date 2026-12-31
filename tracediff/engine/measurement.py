"""Compare capture conditions without reading the current machine or any payloads."""

DEFAULT_IO_LIMIT = 8
MAX_IO_LIMIT = 128
PROFILERS = ("settrace", "settrace+monitoring")
COMMANDS = ("exec", "exec-json", "exec-text", "exec-steps")
MODE = ("collector", "lines", "io")
RUNTIME = ("implementation", "python", "platform", "machine")


def measurement(run):
    """Older Python captures have mode evidence but not interpreter information."""
    if "measurement" in run["meta"]:
        return run["meta"]["measurement"]
    profiles = [n["profile"] for n in run["nodes"] if "profile" in n]
    if profiles:
        return {
            "collector": "settrace+monitoring"
            if any("hit_lines" in p for p in profiles)
            else "settrace",
            "lines": any(p["line_metrics"] for p in profiles),
            "io": any(p["io_count"] for p in profiles),
        }
    return {}


def check_timing(runs):
    """Check every sample, including variation *within* either version."""
    runs = tuple(runs)
    stamps = [measurement(r) for r in runs]
    # A missing optional budget means the historical eight-pair default.
    limits = {
        s.get("io_limit", DEFAULT_IO_LIMIT)
        for s in stamps
        if s.get("io") and s["collector"] in PROFILERS
    }
    sdk = [s for s in stamps if s.get("io") and s["collector"] == "sdk"]
    budgets = {s["max_chars"] for s in sdk if "max_chars" in s}
    differences = []
    warnings = []
    for fields, code in ((MODE, "CAPTURE_MODE_MISMATCH"), (RUNTIME, "RUNTIME_MISMATCH")):
        changed = [k for k in fields if len({s[k] for s in stamps if k in s}) > 1]
        if fields == MODE and len(limits) > 1:
            changed.append("io_limit")
        if fields == MODE and len(budgets) > 1:
            changed.append("max_chars")
        if changed:
            differences.extend(changed)
            warnings.append(code)
    # A historical SDK run may have a custom, unknown character budget.
    optional = {"io_limit", "max_chars"}
    if (budgets and any("max_chars" not in s for s in sdk)) or any(
        s.keys() - optional != stamps[0].keys() - optional for s in stamps
    ):
        warnings.append("MEASUREMENT_MISSING")
    if len({r["meta"]["case_id"] for r in runs}) > 1:
        differences.append("case_id")
        warnings.append("CASE_MISMATCH")
    # The stamp identifies TraceDiff's launcher, not the child runtime.
    verified = "python" in stamps[0] and stamps[0]["collector"] not in COMMANDS
    status = "incomparable" if warnings else "matched" if verified else "unverified"
    return {"status": status, "differences": differences}, warnings
