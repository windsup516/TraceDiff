"""Timing verdicts require compatible capture settings, not just two numbers."""

from copy import deepcopy

import pytest

from tracediff import TraceError, compare, trends
from tracediff.report import gate

STAMP = {
    "collector": "settrace",
    "lines": False,
    "io": True,
    "implementation": "cpython",
    "python": "3.12.3",
    "platform": "linux",
    "machine": "x86_64",
}


@pytest.mark.parametrize(
    ("field", "value", "warning"),
    [
        ("lines", True, "CAPTURE_MODE_MISMATCH"),
        ("io", False, "CAPTURE_MODE_MISMATCH"),
        ("collector", "sdk", "CAPTURE_MODE_MISMATCH"),
        ("python", "3.12.4", "RUNTIME_MISMATCH"),
        ("implementation", "pypy", "RUNTIME_MISMATCH"),
        ("platform", "darwin", "RUNTIME_MISMATCH"),
        ("machine", "arm64", "RUNTIME_MISMATCH"),
    ],
)
def test_incompatible_times_are_evidence_not_verdicts(run, node, field, value, warning):
    a = run(node("work", None, latency_ms=10), measurement=STAMP, duration_ms=12)
    b = run(node("work", None, latency_ms=80), measurement={**STAMP, field: value}, duration_ms=96)
    original = deepcopy((a, b))
    d = compare(a, b)
    assert (a, b) == original
    assert d["timing_check"] == {"status": "incomparable", "differences": [field]}
    assert d["warnings"] == [warning]
    assert d["summary"]["latency_regressions"] == d["summary"]["changed"] == 0
    assert d["diagnostics"]["slowest_regression"] is None
    item = d["nodes"][0]
    assert not item["exact_match"] and not item["reasons"]
    for stat, delta in [(d["summary"], 84), (item["latency"], 70)]:
        assert stat["trend"] == "incomparable" and not stat["regressed"]
        assert (stat["delta_ms"], stat["delta_pct"]) == (delta, 700)
    policy = gate(d, "latency,total")
    assert policy["failed"] == [] and policy["skipped"] == ["latency", "total"]
    assert gate(d, "incomparable,warning")["failed"] == ["incomparable", "warning"]
    assert gate(d, "latency", max_total_ms=95)["failed"] == ["max_total_ms"]


def test_mismatch_does_not_silence_business_failures_or_invent_unpaired_times(run, node):
    a = run(node("pay", None), measurement=STAMP)
    error = {"type": "Failed", "message": "", "stack": ""}
    b = run(
        node("pay", None, output=99),
        node("fallback", "pay", status="error", error=error, output=None),
        status="error",
        measurement={**STAMP, "lines": True},
    )
    d = compare(a, b)
    assert gate(d, "latency,total,error,output,topology")["failed"] == [
        "error",
        "output",
        "topology",
    ]
    assert d["diagnostics"]["same_input_drift"] == ["pay"]
    assert d["nodes"][0]["latency"]["trend"] == "unpaired"


def test_legacy_compatibility_vs_missing_stamp_on_one_side(run, node):
    a = run(node("work", None), duration_ms=100)
    b = run(node("work", None, latency_ms=200), duration_ms=200)
    legacy = compare(a, b)
    assert legacy["timing_check"]["status"] == "unverified"
    assert legacy["warnings"] == []
    assert gate(legacy, "latency,total")["failed"] == ["latency", "total"]
    a["meta"]["measurement"] = STAMP
    mixed = compare(a, b)
    assert "MEASUREMENT_MISSING" in mixed["warnings"]
    assert mixed["summary"]["trend"] == "incomparable"
    b["meta"]["measurement"] = dict(reversed(list(STAMP.items())))
    checked = compare(a, b)
    assert checked["timing_check"] == {"status": "matched", "differences": []}
    assert gate(checked, "latency,total")["failed"] == ["latency", "total"]


@pytest.mark.parametrize(
    "stamp",
    [
        None,
        [],
        {},
        {**STAMP, "lines": 0},
        {**STAMP, "io": "false"},
        {**STAMP, "host": "private"},
        {**STAMP, "machine": "/some/path"},
        {**STAMP, "platform": ""},
        {**STAMP, "python": False},
        {k: v for k, v in STAMP.items() if k != "machine"},
    ],
)
def test_invalid_measurement_cannot_silently_disable_a_gate(run, stamp):
    with pytest.raises(TraceError) as exc:
        compare(run(), run(measurement=stamp))
    assert exc.value.code == "INVALID_MEASUREMENT"


def test_one_mixed_sample_invalidates_the_whole_timing_verdict_not_error_counts(run, node):
    def samples(version, ms):
        return [
            run(
                node("work", None, latency_ms=ms),
                run_id=f"{version}-{i}",
                version=version,
                duration_ms=ms,
                measurement=dict(STAMP),
            )
            for i in range(5)
        ]

    a, b = samples("v1", 10), samples("v2", 50)
    assert trends(a, b)["overall"]["signal"] == "regression"
    a[3]["meta"]["measurement"]["lines"] = True
    b[0]["meta"]["status"] = "error"
    d = trends(a, b)
    assert d["warnings"] == ["CAPTURE_MODE_MISMATCH"]
    for row in (d["overall"], d["nodes"][0]):
        assert row["signal"] == "incomparable"
        assert row["base"]["n"] == row["target"]["n"] == 5
        assert row["target"]["p95"] == 50 and row["p50"]["delta_ms"] == 40
        assert not row["p95"]["regressed"] and not row["p50"]["regressed"]
    rule = gate(d, "watch,regression,incomparable,error")
    assert rule["failed"] == ["error", "incomparable"]
    assert rule["skipped"] == ["regression", "watch"]


def test_different_cases_do_not_issue_timing_verdicts(run, node):
    a = run(node("price", None), case_id="single", measurement=STAMP)
    b = run(
        node("price", None, latency_ms=500, output="others"),
        case_id="bulk",
        duration_ms=850,
        measurement=STAMP,
    )
    d = compare(a, b)
    assert d["timing_check"] == {"status": "incomparable", "differences": ["case_id"]}
    assert d["warnings"] == ["CASE_MISMATCH"]
    assert d["summary"]["latency_regressions"] == 0 and d["summary"]["delta_ms"] == 600
    assert gate(d, "output,latency,total")["failed"] == ["output"]
    assert gate(d, "output,latency,total")["skipped"] == ["latency", "total"]


def test_missing_measurements_cannot_look_like_a_pass(run, node):
    from tracediff.report import report

    a = run(node("job", None, capture_warnings=["METADATA_ONLY"], input=None, output=None))
    d = compare(a, a)
    d["gate"] = gate(d, "input,output,code,uncovered")
    assert d["gate"]["skipped"] == ["code", "input", "output", "uncovered"]
    assert "PASS" not in report(d)
    assert gate(d, "output,skipped")["failed"] == ["skipped"]
    assert gate(d, "total,skipped")["failed"] == []
    assert gate(compare(run(), run()), "latency")["skipped"] == ["latency"]


def test_error_is_not_an_observed_output(run, node):
    error = {"type": "Exception", "message": "fail", "stack": ""}
    a = run(node("job", None))
    b = run(node("job", None, status="error", output=None, error=error))
    d = compare(a, b)
    assert gate(d, "input,output,error")["skipped"] == ["output"]
    assert gate(d, "input,output,error")["failed"] == ["error"]


@pytest.mark.parametrize("kind", ["legacy-metadata", "failed"])
def test_mixed_evidence_cannot_pass_a_strict_output_check(run, node, kind):
    helper = node("helper", None)
    base = run(helper, node("route", None))
    if kind == "legacy-metadata":
        other = node("route", None, input=None, output=None, capture_warnings=["METADATA_ONLY"])
    else:
        other = node(
            "route",
            None,
            status="error",
            output=None,
            error={"type": "Error", "message": "fail", "stack": ""},
        )
    target = run(helper, other)
    for a, b in ((base, target), (target, base)):
        d = compare(a, b)
        verdict = gate(d, "input,output,skipped")
        assert verdict["skipped"] == (
            ["input", "output"] if kind == "legacy-metadata" else ["output"]
        )
        assert verdict["failed"] == ["skipped"]
        assert not d["summary"]["output_drifts"]
    target["nodes"][0]["output"] = 42
    assert gate(compare(base, target), "output,skipped")["failed"] == ["output"]


def test_no_relative_trend_judgment_for_an_undersized_cohort(run, node):
    a = run(node("job", None))
    b = run(node("job", None), run_id="b", version="next")
    d = trends([a], [b])
    assert gate(d, "regression,watch")["skipped"] == ["regression", "watch"]
    assert gate(d, "regression,skipped,insufficient")["failed"] == ["insufficient", "skipped"]


@pytest.mark.parametrize("other_signal", ["stable", "regression", "watch"])
def test_partial_timing_evidence_on_a_rare_paired_step(run, node, other_signal):
    def samples(version):
        items = []
        for i in range(5):
            slow = version == "b" and (
                other_signal == "regression" or (other_signal == "watch" and i == 4)
            )
            steps = [node("common", None, latency_ms=150 if slow else 100)]
            if i == 0 or version == "b":
                steps.append(node("rare", None))
            items.append(run(*steps, run_id=f"{version}{i}", version=version))
        return items

    d = trends(samples("a"), samples("b"))
    assert [n["signal"] for n in d["nodes"]] == [other_signal, "insufficient"]
    assert d["overall"]["signal"] == "stable"
    policy = gate(d, "regression,watch,insufficient,skipped")
    expected = [] if other_signal == "stable" else [other_signal]
    assert policy["failed"] == sorted([*expected, "insufficient"])
    assert policy["skipped"] == []
    assert gate(d, "insufficient")["failed"] == ["insufficient"]
    assert gate(d, "skipped")["failed"] == []


def test_one_sided_steps_are_not_undersampled_pairs(run, node):
    def group(version):
        return [run(node(version, None), version=version, run_id=f"{version}{i}") for i in range(5)]

    result = trends(group("a"), group("b"))
    assert [n["signal"] for n in result["nodes"]] == ["removed", "added"]
    assert not gate(result, "regression,watch")["failed"]


@pytest.mark.parametrize("warning", ["GENERATOR_OUTPUT_OMITTED", "SUSPENDED"])
def test_unobserved_return_is_not_json_null_but_arguments_remain_useful(run, node, warning):
    from tracediff.impact import impact

    recorded = run(node("stream", None, input=1, output={"value": 10}))
    incomplete = run(node("stream", None, input=2, output=None, capture_warnings=[warning]))
    for a, b in [(recorded, incomplete), (incomplete, recorded)]:
        d = compare(a, b)
        item = d["nodes"][0]
        assert item["reasons"] == ["input_changed"]
        assert item["io_diff"]["comparable"] and not item["io_diff"]["output_comparable"]
        assert item["io_diff"]["output_ops"] == []
        d["gate"] = gate(d, "output,skipped")
        assert d["gate"]["failed"] == ["skipped"]
        assert d["gate"]["skipped"] == ["output"]
        assert impact(d)["not_scored"] == {"io": 0, "output": 1}


def test_null_return_is_a_comparable_output_without_an_omission_warning(run, node):
    a = run(node("work", None, output=None))
    b = run(node("work", None, output=0))
    d = compare(a, b)
    assert d["nodes"][0]["io_diff"]["output_comparable"]
    assert gate(d, "output,skipped")["failed"] == ["output"]
