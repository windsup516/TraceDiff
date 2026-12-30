"""Same-code, different-instrumentation regression tests. Never assume a particular CPU speed."""

import json
import sys

from tracediff import compare, load_run, trace_node, trace_run
from tracediff.cli import main
from tracediff.demo.generator import dump_run
from tracediff.storage.repository import Catalog


def test_profiler_stamps_and_skips_only_relative_gates(tmp_path, capsys):
    entry = tmp_path / "cost.py"
    entry.write_text("def price(n):\n    return n * 2\nprice(12)\n")
    traces = tmp_path / "traces"
    for label, flags in [("A", []), ("B", ["--lines"])]:
        assert (
            main(["run", "--label", label, "--dir", str(traces), "--io", *flags, str(entry)]) == 0
        )
    assert "CAPTURE_MODE_MISMATCH" in capsys.readouterr().err
    store = Catalog(traces)
    b, a = [store.get(m["run_id"]) for m in store.rows]
    stamp = a["meta"]["measurement"]
    assert stamp["collector"] == "settrace" and stamp["io"] and not stamp["lines"]
    assert stamp["python"] == ".".join(map(str, sys.version_info[:3]))
    assert stamp["implementation"] == sys.implementation.name
    assert set(stamp) == {
        "collector",
        "lines",
        "io",
        "python",
        "implementation",
        "platform",
        "machine",
    }
    assert b["meta"]["measurement"] == {**stamp, "lines": True}
    assert all("measurement" not in row for row in a["nodes"])
    cases = [
        (["diff", a["meta"]["run_id"], b["meta"]["run_id"]], "latency,total"),
        (["suite", "A", "B"], "latency,total"),
        (["trends", "A", "B", "--case", "cost.py"], "regression,watch"),
    ]
    for args, checks in cases:
        cmd = [*args, "--dir", str(traces)]
        assert main([*cmd, "--fail-on", checks]) == 0
        text = capsys.readouterr().out
        assert "CAPTURE_MODE_MISMATCH" in text and "skipped" in text.lower()
        assert main([*cmd, "--fail-on", "incomparable", "--format", "json"]) == 1
        d = json.loads(capsys.readouterr().out)
        record = d["cases"][0] if "cases" in d else d
        assert record["timing_check"]["differences"] == ["lines"]
    assert main(["suite", "A", "B", "--dir", str(traces)]) == 1  # default includes warning


def test_stamps_do_not_mask_real_io_or_coverage_changes(tmp_path, capsys):
    entry = tmp_path / "task.py"
    for version, flags, fee in [("before", [], 0), ("after", ["--lines"], 600)]:
        entry.write_text(
            f"def fee(n):\n    if n>7:\n        return {fee + 1}\n    return {fee}\nfee(3)\n"
        )
        assert (
            main(["run", "--dir", str(tmp_path), "--io", "--label", version, *flags, str(entry)])
            == 0
        )
    capsys.readouterr()
    b, a = Catalog(tmp_path).rows
    assert (
        main(
            [
                "diff",
                a["run_id"],
                b["run_id"],
                "--dir",
                str(tmp_path),
                "--fail-on",
                "output,uncovered,latency,total",
                "--format",
                "json",
            ]
        )
        == 1
    )
    d = json.loads(capsys.readouterr().out)
    assert d["gate"]["failed"] == ["output", "uncovered"]
    assert d["gate"]["skipped"] == ["latency", "total"]
    assert d["summary"]["output_drifts"] == 1


def test_legacy_profiler_modes_are_detected_even_in_compact_cohorts(tmp_path):
    from tracediff import trends

    entry = tmp_path / "calc.py"
    entry.write_text("def calc(n):\n    return n+1\ncalc(3)\n")
    for label, flags in [("A", []), ("B", ["--lines"])]:
        assert main(["run", "--dir", str(tmp_path), "--label", label, *flags, str(entry)]) == 0
    for path in tmp_path.glob("*/*.jsonl"):
        run = load_run(path)
        run["meta"].pop("measurement", None)
        path.write_text(dump_run(run))
    store = Catalog(tmp_path)
    pair = [store.get(r["run_id"]) for r in store.rows]
    result = compare(*pair)
    assert result["summary"]["trend"] == "incomparable"
    assert "CAPTURE_MODE_MISMATCH" in result["warnings"]
    series = trends(store.cohort("A", "calc.py", 5), store.cohort("B", "calc.py", 5))
    assert series["overall"]["signal"] == "incomparable"


def test_sdk_capture_cost_uses_its_own_mode(tmp_path):
    def capture(mode):
        with trace_run("one", directory=tmp_path, capture=mode, strict=True) as rec:
            with trace_node("work"):
                pass
        return load_run(rec.path)

    a, b = capture("full"), capture("metadata")
    assert a["meta"]["measurement"]["collector"] == "sdk"
    assert compare(a, b)["timing_check"]["differences"] == ["io"]
