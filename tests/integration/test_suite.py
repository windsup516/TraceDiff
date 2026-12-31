import json

import pytest

from tracediff import compare
from tracediff.cli import main
from tracediff.demo.generator import dump_run


def test_same_inputs_are_a_lead_not_a_causal_claim(run, node):
    a = run(
        node("shipping", None, output={"fee": 0}), node("total", "shipping", input=0, output=100)
    )
    b = run(
        node("shipping", None, output={"fee": 5}), node("total", "shipping", input=5, output=105)
    )
    d = compare(a, b)
    assert d["diagnostics"]["same_input_drift"] == ["shipping"]
    assert d["diagnostics"]["upstream_drift"] == [{"node_id": "total", "parents": ["shipping"]}]


def test_masked_or_ignored_inputs_not_presented_as_equal(pair, run, node):
    a = run(node("p", None, input={"secret": "[REDACTED]"}))
    b = run(node("p", None, input={"secret": "[REDACTED]"}, output=20))
    assert not compare(a, b)["diagnostics"]["same_input_drift"]
    a = run(node("p", None, input={"time": 12}))
    b = run(node("p", None, input={"time": 14}, output=20))
    assert not compare(a, b, ignore=["/input/time"])["diagnostics"]["same_input_drift"]


def test_metadata_only_no_false_io_drift(pair):
    item = pair(right={"input": None, "output": None, "capture_warnings": ["METADATA_ONLY"]})
    assert not item["exact_match"]
    assert item["status"] == "unchanged"
    assert not item["io_diff"]["comparable"]


def test_latest_pairs_missing_and_unmatched(tmp_path, node, run, capsys):
    for i, (version, case, answer) in enumerate(
        (("a", "x", 1), ("b", "x", 0), ("b", "x", 1), ("a", "y", 2), ("b", "z", 3))
    ):
        r = run(
            node("work", None, output=answer),
            version=version,
            case_id=case,
            run_id=str(i),
            started_at=f"2026-01-01T00:00:0{i}Z",
        )
        (tmp_path / f"{i}.jsonl").write_text(dump_run(r), encoding="utf-8")
    args = ["suite", "a", "b", "--dir", str(tmp_path), "--format", "json"]
    assert main(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert [r["state"] for r in result["cases"]] == ["pass", "missing", "new"]
    assert result["cases"][0]["target_id"] == "2"
    assert result["failed"] == ["y"]
    assert main(args + ["--fail-on", "new"]) == 1
    assert json.loads(capsys.readouterr().out)["failed"] == ["z"]
    assert main(args + ["--fail-on", "output"]) == 0


def test_suite_requires_complete_catalog(tmp_path, capsys):
    (tmp_path / "bad.jsonl").write_text("invalid")
    assert main(["suite", "a", "b", "--dir", str(tmp_path)]) == 2
    assert "CATALOG_ISSUES" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["a", "b"], ["v1", "v1"], ["v1", "v2", "--fail-on", "typo"]])
def test_invalid_suite(args):
    assert main(["suite", *args, "--demo"]) == 2


def test_actual_checkout(tmp_path, capsys):
    from examples.checkout import collect

    result = collect(tmp_path)
    assert result["baseline"]["exact-limit"] == 10000
    assert result["candidate"]["exact-limit"] == 10600
    assert result["fixed"] == result["baseline"]
    args = ["--dir", str(tmp_path), "--format", "json"]
    assert main(["suite", "baseline", "candidate", *args]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["failed"] == ["exact-limit"]
    bad = next(c for c in report["cases"] if c["state"] == "fail")
    assert bad["diagnostics"]["same_input_drift"] == ["shipping"]
    assert bad["diagnostics"]["upstream_drift"][0]["node_id"] == "total"
    assert "fee_cents" not in json.dumps(report)
    assert main(["suite", "baseline", "fixed", *args]) == 0


def test_suite_names_gates_without_evidence_and_can_require_them(tmp_path, node, run, capsys):
    for name in ("a", "b"):
        data = run(
            node("job", None, input=None, output=None, capture_warnings=["METADATA_ONLY"]),
            version=name,
            run_id=name,
        )
        (tmp_path / (name + ".jsonl")).write_text(dump_run(data))
    args = ["suite", "a", "b", "--dir", str(tmp_path), "--fail-on"]
    assert main([*args, "output"]) == 0
    text = capsys.readouterr().out.lower()
    assert "skipped" in text and "output" in text and "pass" not in text
    assert main([*args, "output,skipped", "--format", "json"]) == 1
    case = json.loads(capsys.readouterr().out)["cases"][0]
    assert case["failed"] == ["skipped"] and case["skipped"] == ["output"]


def test_strict_suite_limits_node_hints_and_reports_missing_outputs(tmp_path, run, node, capsys):
    for label in ("v1", "v2"):
        nodes = [
            node(f"step-{i:03}", None, output=None, capture_gaps={"output": [""]})
            for i in range(52)
        ]
        data = run(*nodes, run_id=label, version=label)
        (tmp_path / (label + ".jsonl")).write_text(dump_run(data))
    args = ["suite", "v1", "v2", "--dir", str(tmp_path), "--fail-on", "output,skipped"]
    assert main(args) == 1
    output = capsys.readouterr().out
    assert "Unverified output: step-000" in output and "step-051" not in output
    assert main([*args, "--format", "json"]) == 1
    case = json.loads(capsys.readouterr().out)["cases"][0]
    assert case["unverified_io"]["output"] == {
        "count": 52,
        "nodes": [f"step-{i:03}" for i in range(40)],
    }
