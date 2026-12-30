"""A small execution-impact contract for PR checks and coding agents."""

import json

import pytest

from tracediff.cli import main
from tracediff.demo.generator import dump_run


def test_impact_reports_edits_separately_from_downstream_effects_and_never_copies_source(capsys):
    args = [
        "diff",
        "energy-v1",
        "energy-v2",
        "--demo",
        "--format",
        "impact",
        "--fail-on",
        "uncovered,output",
    ]
    assert main(args) == 1
    text = capsys.readouterr().out
    d = json.loads(text)
    assert d["gate"]["failed"] == ["output", "uncovered"]
    assert d["summary"]["code_changes"] == 3 and d["summary"]["output_drifts"] == 2
    assert d["timing_check"]["status"] == "unverified"
    edits = {c["node_id"]: c for c in d["edits"]}
    cold = edits["energy.py::night_rebate"]
    assert cold["location"] == "energy.py:23" and cold["observation"] == "not_called"
    assert edits["energy.py::usage_fee"]["observation"] == "hit"
    assert edits["energy.py::peak_wh"]["missed_lines"] == []
    assert set(x["node_id"] for x in d["findings"]) == {
        "energy.py::usage_fee",
        "energy.py::invoice",
    }
    assert "cents_per_kwh" not in text and "price_cents" not in text and "12980" not in text
    assert len(text) < 5000
    assert main(args) == 1 and capsys.readouterr().out == text


@pytest.mark.parametrize("lines,expectation", [([], "unknown"), (["--lines"], "partial")])
def test_impact_distinguishes_unknown_from_missed_lines(tmp_path, capsys, lines, expectation):
    script = tmp_path / "task.py"
    for label, fee in [("A", 1), ("B", 2)]:
        script.write_text(
            f"def fee(n):\n    if n==0:\n        return {fee}\n    return {fee + 1}\nfee(1)\n"
        )
        assert main(["run", "--dir", str(tmp_path), "--label", label, *lines, str(script)]) == 0
    capsys.readouterr()
    a, b = [str(next((tmp_path / v).glob("*.jsonl"))) for v in ("A", "B")]
    assert main(["diff", a, b, "--format", "impact", "--fail-on", "uncovered"]) == int(bool(lines))
    d = json.loads(capsys.readouterr().out)
    e = d["edits"][0]
    assert e["observation"] == expectation
    assert e["missed_lines"] == ([3] if lines else None)
    assert d["not_scored"]["io"] == 2
    assert d["summary"]["output_drifts"] == 0


def test_impact_minimizes_data_and_marks_mixed_capture(tmp_path, node, run, capsys):
    stamp = {"collector": "settrace", "lines": False, "io": True}
    a = run(
        node("pay", None, input="private_input", output={"private_field": "old_value"}),
        measurement=stamp,
    )
    b = run(
        node(
            "pay",
            None,
            input="private_input",
            output={"private_field": "new_value"},
            latency_ms=300,
        ),
        node(
            "child",
            "pay",
            status="error",
            output=None,
            error={"type": "Failed", "message": "private_message", "stack": "private_stack"},
        ),
        measurement={**stamp, "lines": True},
        run_id="other",
        version="B",
    )
    paths = []
    for label, data in [("A", a), ("B", b)]:
        path = tmp_path / (label + ".jsonl")
        path.write_text(dump_run(data))
        paths.append(str(path))
    assert (
        main(["diff", *paths, "--format", "impact", "--fail-on", "error,output,latency,total"]) == 1
    )
    text = capsys.readouterr().out
    assert not any(p in text for p in ("private_", "old_value", "new_value", str(tmp_path)))
    d = json.loads(text)
    assert d["gate"]["skipped"] == ["latency", "total"]
    assert d["gate"]["failed"] == ["error", "output"]
    assert d["findings"][0]["node_id"] == "child"
    assert d["findings"][1]["reasons"] == ["output_changed"]
    assert "delta_ms" not in d["findings"][1]


def test_impact_bounds_findings_without_changing_policy(tmp_path, node, run, capsys):
    paths = []
    for side in (0, 1):
        path = tmp_path / (str(side) + ".jsonl")
        inputs = [node(f"n{i:03}", None, output=side) for i in range(85)]
        path.write_text(dump_run(run(*inputs)))
        paths.append(str(path))
    assert main(["diff", *paths, "--format", "impact", "--fail-on", "output"]) == 1
    d = json.loads(capsys.readouterr().out)
    assert d["summary"]["output_drifts"] == 85
    assert len(d["findings"]) == 40 and d["omitted"]["findings"] == 45
    assert d["gate"]["failed"] == ["output"]


def test_deletions_and_unsampled_late_calls_never_claim_full_visibility(tmp_path, capsys):
    script = tmp_path / "pricing.py"
    for version, source in [
        ("before", "def old(): return 0\ndef fee(i):\n    unused=0\n    return 0 if i<8 else 10\n"),
        ("after", "def fee(i):\n    return 0 if i<8 else 10\n"),
    ]:
        script.write_text(source + "for i in range(9): fee(i)\n")
        assert (
            main(
                ["run", "--dir", str(tmp_path), "--io", "--label", version, "--lines", str(script)]
            )
            == 0
        )
    capsys.readouterr()
    paths = [str(next((tmp_path / v).glob("*.jsonl"))) for v in ("before", "after")]
    assert main(["diff", *paths, "--format", "impact", "--fail-on", "uncovered"]) == 0
    d = json.loads(capsys.readouterr().out)
    edits = {e["node_id"]: e for e in d["edits"]}
    assert edits["pricing.py::old"]["observation"] == "removed"
    assert edits["pricing.py::fee"]["observation"] == "no_target_lines"
    assert d["sampled_io_nodes"] == 1 and "LIMITED_CAPTURE" in d["warnings"]


def test_unknown_line_coverage_stays_unknown_in_a_strict_check(tmp_path, capsys):
    script = tmp_path / "work.py"
    for version, value in [("a", 1), ("b", 2)]:
        script.write_text(f"def run(): return {value}\nrun()\n")
        assert main(["run", "--dir", str(tmp_path), "--label", version, str(script)]) == 0
    capsys.readouterr()
    paths = [str(next((tmp_path / v).glob("*.jsonl"))) for v in ("a", "b")]
    assert main(["diff", *paths, "--format", "impact", "--fail-on", "uncovered,skipped"]) == 1
    d = json.loads(capsys.readouterr().out)
    assert d["gate"]["skipped"] == ["uncovered"] and d["gate"]["failed"] == ["skipped"]
    assert d["edits"][0]["observation"] == "unknown"
