import json

import pytest


@pytest.mark.parametrize(
    "case,code",
    [
        ("V01", "DUPLICATE_NODE_ID"),
        ("V02", "INVALID_LATENCY"),
        ("V03", "INVALID_THRESHOLD"),
        ("V04", "INCOMPLETE_RUN"),
        ("V05", "INVALID_JSONL"),
        ("V06", "MIXED_RUN_ID"),
        ("V07", "NODE_COUNT_MISMATCH"),
        ("V08", "UNSUPPORTED_SCHEMA_VERSION"),
    ],
    ids=lambda x: x,
)
def test_bad_data(case, code, node, run, tmp_path):
    from tracediff.engine import compare, TraceError
    from tracediff.storage import load_run

    n = node("A", None)
    a = run(n)
    b = run(n)
    if case == "V01":
        b = run(n, n)
    elif case == "V02":
        b = run({**n, "latency_ms": -1})
    elif case == "V06":
        b["nodes"][0]["run_id"] = "other"
    elif case == "V07":
        b["meta"]["node_count"] = 7
    elif case == "V08":
        b["meta"]["schema_version"] = 2
    with pytest.raises(TraceError) as exc:
        if case in {"V04", "V05"}:
            path = tmp_path / "trace.jsonl"
            path.write_text(json.dumps(n) + "\n" + ("{bad\n" if case == "V05" else ""))
            load_run(path)
        else:
            compare(a, b, threshold_pct=-1 if case == "V03" else 20)
    assert exc.value.code == code
    if case == "V05":
        assert "2" in str(exc.value)


@pytest.mark.parametrize(
    "base,target,status",
    [
        pytest.param(0, 0, None, id="V09"),
        pytest.param(0, 3, "added", id="V10"),
        pytest.param(3, 0, "removed", id="V11"),
    ],
)
def test_empty(run, node, base, target, status):
    from tracediff.engine import compare

    nodes = [node(i, None) for i in "ABC"]
    s = compare(run(*nodes[:base]), run(*nodes[:target]))["summary"]
    for state in ("added", "removed", "changed", "unchanged", "error"):
        assert s[state] == (3 if state == status else 0)


def test_V12_order_independent(run, node):
    from tracediff.engine import compare

    a, b = node("a", None), node("b", "a")
    assert compare(run(a, b), run(b, a)) == compare(run(b, a), run(a, b))


def test_V13_parallel(run, node):
    from tracediff.engine import compare

    a = run(node("a", None), node("b", None, latency_ms=150), duration_ms=150)
    s = compare(a, a)["summary"]
    assert s["total_base_ms"] == s["total_target_ms"] == 150


def test_V14_self_comparison(run, node):
    from tracediff.engine import compare

    a = run(node("a", None))
    summary = compare(a, a)["summary"]
    assert summary["unchanged"] == 1
    assert summary["added"] == summary["removed"] == summary["latency_regressions"] == 0


def test_V15_case_warning(run):
    from tracediff.engine import compare

    assert "CASE_MISMATCH" in compare(run(), run(case_id="other"))["warnings"]


def test_V16_reproducible(run, node):
    from tracediff.engine import compare

    a = run(node("a", None), node("b", "a"))
    b = run(node("b", None, output={"x": "new"}), node("c", "b"))
    assert len({json.dumps(compare(a, b)) for _ in range(100)}) == 1
