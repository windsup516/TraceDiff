"""Measure elapsed time inside a known workload, independently of profiler estimates."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from tracediff import compare, load_run
from tracediff.report import gate

ROOT = Path(__file__).resolve().parents[1]
WORKLOAD = """from time import perf_counter_ns

def compute(n):
    total = 0
    for i in range(n):
        total += i
    return total

n = {iterations}
start = perf_counter_ns()
answer = compute(n)
end = perf_counter_ns()
assert answer == n * (n - 1) // 2
print((end - start) / 1e6)
"""


def measure(folder, iterations, repeats):
    file = folder / "work.py"
    file.write_text(WORKLOAD.format(iterations=iterations), encoding="utf-8")
    flags = {"native": [], "function": ["--io"], "lines": ["--io", "--lines"]}
    if hasattr(sys, "monitoring"):
        flags["hits"] = ["--io", "--hits"]
    rows = {name: [] for name in flags}
    latest = {}
    for i in range(repeats + 1):
        # Rotate the order between rounds. Each measurement uses a fresh interpreter.
        order = list(flags)
        start = i % len(order)
        for mode in order[start:] + order[:start]:
            cmd = [sys.executable]
            out = folder / f"round-{i}"
            if flags[mode]:
                cmd += ["-m", "tracediff", "run", "--label", mode, "--dir", str(out), *flags[mode]]
            p = subprocess.run(
                [*cmd, str(file)], cwd=ROOT, capture_output=True, text=True, timeout=60
            )
            if p.returncode:
                raise RuntimeError(p.stderr)
            if i:
                rows[mode].append(float(p.stdout))
            if i == repeats and flags[mode]:
                latest[mode] = load_run(next((out / mode).glob("*.jsonl")))
    d = compare(latest["function"], latest["lines"])
    policy = gate(d, "latency,total")
    if (
        d["summary"]["code_changes"]
        or d["summary"]["output_drifts"]
        or policy["skipped"] != ["latency", "total"]
    ):
        raise RuntimeError("Different collectors must not issue a relative timing verdict")
    if "hits" in latest:

        def observed(mode):
            profile = next(n["profile"] for n in latest[mode]["nodes"] if n["name"] == "compute")
            return (
                profile["hit_lines"] if mode == "hits" else [x[0] for x in profile["line_metrics"]]
            )

        if observed("lines") != observed("hits"):
            raise RuntimeError("Line observations disagree on the reference loop")
    return {
        "python": platform.python_version(),
        "platform": sys.platform,
        "machine": platform.machine(),
        "iterations": iterations,
        "warmups_per_mode": 1,
        "repeats": repeats,
        "median_ms": {k: median(times) for k, times in rows.items()},
        "samples_ms": rows,
        "cross_mode_check": {
            "warnings": d["warnings"],
            "skipped": policy["skipped"],
            "latency_regressions": d["summary"]["latency_regressions"],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if min(args.iterations, args.repeats) < 1:
        parser.error("Use positive --iterations and --repeats")
    with TemporaryDirectory(prefix="tracediff-profile-") as tmp:
        print(json.dumps(measure(Path(tmp), args.iterations, args.repeats), indent=2))


if __name__ == "__main__":
    main()
