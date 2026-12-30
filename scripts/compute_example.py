"""Regenerate the two public computation traces using actual local executions.

Only bundled, public example source is recorded here. The displayed timing values are
examples from one machine. IDs and timestamps are pinned so the default demo remains stable.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from tracediff import load_run
from tracediff.demo.generator import dump_run

ROOT = Path(__file__).resolve().parents[1]
LABELS = {
    "energy.py": ("计算入口", "Entry point"),
    "invoice": ("生成电费账单", "Invoice"),
    "usage_fee": ("用电费用", "Usage fee"),
    "peak_wh": ("计算峰值", "Peak demand"),
    "demand_fee": ("峰值费用", "Demand fee"),
    "night_rebate": ("夜间优惠", "Night rebate"),
}


def build(output):
    output = Path(output)
    output.mkdir(exist_ok=True, parents=True)
    original = (ROOT / "examples/energy.py").read_text(encoding="utf8")
    revised = original.replace("cents_per_kwh = 50", "cents_per_kwh = 55").replace(
        "return kwh * 3", "return kwh * 4"
    )
    revised = revised.replace(
        "return max(sum(readings[i : i + 60]) for i in range(len(readings) - 59))",
        "from itertools import accumulate\n    from operator import sub\n"
        "    totals = list(accumulate(readings, initial=0))\n"
        "    return max(map(sub, totals[60:], totals))",
    )
    with TemporaryDirectory() as folder:
        entry = Path(folder) / "energy.py"
        for i, source in enumerate((original, revised)):
            label = "energy-" + ("v1" if not i else "v2")
            entry.write_text(source, encoding="utf-8")
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tracediff",
                    "run",
                    "--label",
                    label,
                    "--case",
                    "electricity",
                    "--dir",
                    folder,
                    "--source",
                    "--io",
                    "--lines",
                    str(entry),
                ],
                check=True,
                cwd=ROOT,
            )
            run = load_run(next((Path(folder) / label).glob("*.jsonl")))
            run["meta"].update(
                run_id=label, started_at=f"2026-05-15T09:0{i}:00Z", label="Electricity bill"
            )
            for row in run["nodes"]:
                row["run_id"] = label
                zh, en = LABELS[row["name"]]
                row.update(name=zh, tags={"name_en": en})
            data = dump_run(run)
            assert folder not in data
            (output / (label + ".jsonl")).write_text(data, encoding="utf8")
            print(label, json.dumps(run["meta"]))


if __name__ == "__main__":
    build(ROOT / "tracediff" / "demo" / "compute")
