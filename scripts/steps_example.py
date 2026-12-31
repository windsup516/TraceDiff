"""Re-record the public cross-language example. Requires Node.js and Go only here.

Build outside the measurement. Pin display IDs and dates to keep the demo's
default pair stable. Preserve actual times; do not infer a language speedup.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from tracediff import compare, load_run
from tracediff.demo.generator import dump_run
from tracediff.report import gate

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "steps"
LABELS = {
    "process": ("程序进程", "Process"),
    "shipping": ("运费计算", "Shipping"),
    "invoice": ("订单结算", "Invoice"),
}


def _run(command):
    env = {k: v for k, v in os.environ.items() if k not in ("TRACEDIFF_STEPS", "TRACEDIFF_STEP_IO")}
    return subprocess.check_output(command, cwd=ROOT, env=env, timeout=120)


def build(output):
    captures = []
    with TemporaryDirectory() as folder:
        executable = Path(folder) / ("bill.exe" if os.name == "nt" else "bill")
        _run(["go", "build", "-o", executable, EXAMPLES / "checkout.go"])
        for i, (rid, label, command, amount) in enumerate(
            (
                ("cart-node", "Node.js", ["node", EXAMPLES / "checkout.mjs", "baseline"], 10000),
                ("cart-go", "Go", [executable, "candidate"], 10600),
            )
        ):
            native = _run(command)
            observed = _run(
                [
                    sys.executable,
                    "-m",
                    "tracediff",
                    "exec",
                    "--case",
                    "exact-limit",
                    "--label",
                    label,
                    "--dir",
                    folder,
                    "--steps",
                    "--io",
                    "--",
                    *command,
                ]
            )
            if native != observed or json.loads(observed) != {"total_cents": amount}:
                raise ValueError("Unexpected checkout result")
            (path,) = (Path(folder) / label).glob("*.jsonl")
            run = load_run(path)
            run["meta"].update(run_id=rid, started_at=f"2026-05-14T09:0{i}:00Z", label="Checkout")
            for node in run["nodes"]:
                zh, en = LABELS[node["node_id"]]
                node.update(run_id=rid, name=zh, tags={"name_en": en})
            captures.append(run)
    diff = compare(*captures)
    if (
        gate(diff, "output,skipped")["failed"] != ["output"]
        or diff["diagnostics"]["same_input_drift"] != ["shipping"]
        or diff["summary"]["output_drifts"] != 2
    ):
        raise ValueError("Missing cross-language regression")
    output = Path(output)
    output.mkdir(exist_ok=True, parents=True)
    for run in captures:
        path = output / (run["meta"]["run_id"] + ".jsonl")
        path.write_text(dump_run(run), encoding="utf-8")
        print(path.name, run["meta"]["duration_ms"], "ms")


if __name__ == "__main__":
    build(ROOT / "tracediff" / "demo" / "compute")
