"""Measure local capture costs for tiny sequential calls, not application latency."""

from __future__ import annotations

import argparse
import math
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tracediff import trace_node, trace_run


def measure(directory: Path, mode: str, runs: int, nodes: int, size: int):
    sample = "x" * size

    def work(value):
        return {"size": len(value)}

    steps = [trace_node(f"n{i}", parent_id=f"n{i - 1}" if i else None)(work) for i in range(nodes)]
    samples = []
    stored = 0
    for i in range(runs + 5):
        start = perf_counter_ns()
        if mode == "plain":
            for _ in steps:
                work(sample)
        else:
            with trace_run(
                "bench",
                directory=directory,
                strict=True,
                enabled=mode != "disabled",
                capture="full" if mode == "disabled" else mode,
            ) as rec:
                for step in steps:
                    step(sample)
        elapsed = (perf_counter_ns() - start) / 1e6
        if i >= 5:
            samples.append(elapsed)
        if mode in {"metadata", "full"}:
            if not rec.published:
                raise RuntimeError("Capture is disabled. Check TRACEDIFF_DISABLED.")
            stored = rec.path.stat().st_size
            rec.path.unlink()
    samples.sort()
    return samples[math.ceil(0.50 * runs) - 1], samples[math.ceil(0.95 * runs) - 1], stored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--nodes", type=int, default=8)
    parser.add_argument("--chars", type=int, default=128)
    args = parser.parse_args()
    if args.runs < 1 or args.nodes < 1 or args.chars < 0:
        parser.error("Use positive --runs, --nodes and nonnegative --chars")
    print(
        f"{platform.system()} · Python {platform.python_version()} · {args.runs} runs · "
        f"{args.nodes} nodes · {args.chars} chars/input"
    )
    print("mode          p50 (ms)  p95 (ms)  last JSONL bytes")
    with TemporaryDirectory(prefix="tracediff-bench-") as root:
        for mode in ("plain", "disabled", "metadata", "full"):
            p50, p95, size = measure(Path(root), mode, args.runs, args.nodes, args.chars)
            print(f"{mode:12} {p50:9.4f} {p95:9.4f}  {size:>10}")


if __name__ == "__main__":
    main()
