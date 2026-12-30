"""Bounded opt-in I/O evidence. A larger sample is not a changed result."""

import json

import pytest

from tracediff import TraceError, compare, load_run
from tracediff.cli import main, parser
from tracediff.profiling.watch import command
from tracediff.report import gate


def record(tmp_path, label, change=0, limit=None, *, calls=12):
    p = tmp_path / "batch.py"
    p.write_text(
        "def price(i):\n"
        f"    return [i, {change} if i == 8 else 0]\n"
        f"for i in range({calls}): price(i)\n"
    )
    extra = [] if limit is None else ["--io-limit", str(limit)]
    assert main(["run", "--dir", str(tmp_path), "--label", label, "--io", *extra, str(p)]) == 0
    return load_run(next((tmp_path / label).glob("*.jsonl")))


def test_late_regression_is_detected_only_when_the_ninth_call_is_captured(tmp_path, capsys):
    old = record(tmp_path, "A")
    bad = record(tmp_path, "B", change=600)
    d = compare(old, bad)
    assert not d["summary"]["output_drifts"] and "LIMITED_CAPTURE" in d["warnings"]
    full = record(tmp_path, "C", limit=12)
    drift = record(tmp_path, "D", change=600, limit=12)
    d = compare(full, drift)
    assert d["summary"]["output_drifts"] == 1 and d["timing_check"]["status"] == "matched"
    assert gate(d, "output")["failed"] == ["output"]
    price = next(n for n in d["nodes"] if n["name"] == "price")
    assert price["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/8/1", "before": 0, "after": 600}
    ]
    assert not price["target"].get("capture_warnings")
    capsys.readouterr()
    paths = [str(next((tmp_path / v).glob("*.jsonl"))) for v in ("A", "B")]
    assert main(["diff", *paths, "--format", "impact"]) == 0
    impact = json.loads(capsys.readouterr().out)
    assert impact["sampled_io_nodes"] == 1
    assert impact["sampled_io"] == [
        {"node_id": "batch.py::price", "base": [8, 12], "target": [8, 12]}
    ]


@pytest.mark.parametrize("limit", [1, 4, 8, 9, 128])
def test_unequal_capture_budgets_do_not_create_spurious_io(tmp_path, limit):
    old = record(tmp_path, "A")
    extended = record(tmp_path, "B", limit=limit)
    for a, b in ((old, extended), (extended, old)):
        d = compare(a, b)
        assert not d["summary"]["output_drifts"] and not d["summary"]["input_drifts"]
        assert d["timing_check"]["differences"] == ([] if limit == 8 else ["io_limit"])
        if limit != 8:
            assert gate(d, "latency,total")["skipped"] == ["latency", "total"]
        item = next(n for n in d["nodes"] if n["name"] == "price")
        assert item["io_diff"]["sample_prefix"] == min(8, limit)
        assert len(old["nodes"][1]["output"]) == 8


def test_genuine_drift_inside_the_common_prefix_is_scored(tmp_path):
    before = record(tmp_path, "A", limit=9)
    after = record(tmp_path, "B", change=600, limit=12)
    d = compare(before, after)
    assert d["summary"]["input_drifts"] == 0 and d["summary"]["output_drifts"] == 1
    assert gate(d, "output,total")["failed"] == ["output"]
    assert gate(d, "output,total")["skipped"] == ["total"]


def test_watch_forwards_io_limit_as_an_option_not_a_script_argument(tmp_path):
    args = parser().parse_args(["watch", "--io", "--io-limit", "64", "batch.py", "--io-limit", "2"])
    cmd = command(args, "batch", tmp_path)
    assert cmd[cmd.index("--io-limit") + 1] == "64"
    assert cmd[-3:] == ["batch.py", "--io-limit", "2"]


@pytest.mark.parametrize(
    "flags", [["--io-limit", "16"], ["--io", "--io-limit", "0"], ["--io", "--io-limit", "129"]]
)
@pytest.mark.parametrize("mode", ["watch", "run"])
def test_invalid_or_implicit_io_budget_never_executes(tmp_path, mode, flags, capsys):
    script = tmp_path / "main.py"
    script.write_text("raise AssertionError('unreachable')\n")
    assert main([mode, "--dir", str(tmp_path), *flags, str(script)]) == 2
    assert "INVALID_IO_LIMIT" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.jsonl"))


@pytest.mark.parametrize("value", [False, None, -1, 0, 129, 8.5])
def test_reject_invalid_io_limit_in_trace(run, value):
    stamp = {"collector": "settrace", "lines": False, "io": True, "io_limit": value}
    with pytest.raises(TraceError) as exc:
        compare(run(), run(measurement=stamp))
    assert exc.value.code == "INVALID_MEASUREMENT"


def test_actual_added_calls_inside_the_observable_budget_are_preserved(tmp_path):
    before = record(tmp_path, "A", calls=7)
    after = record(tmp_path, "B", calls=20)
    price = next(n for n in compare(before, after)["nodes"] if n["name"] == "price")
    assert price["io_diff"]["output_ops"] == [{"op": "add", "path": "/7", "after": [7, 0]}]
    assert "calls_changed" in price["reasons"]


def test_mixed_budget_not_permitted_on_sdk_or_implicit_capture(run):
    for collector, io in [("sdk", True), ("settrace", False)]:
        with pytest.raises(TraceError) as exc:
            compare(
                run(),
                run(measurement={"collector": collector, "lines": False, "io": io, "io_limit": 32}),
            )
        assert exc.value.code == "INVALID_MEASUREMENT"
