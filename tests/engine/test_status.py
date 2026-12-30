import pytest

FAIL = {
    "status": "error",
    "output": None,
    "error": {
        "type": "ValueError",
        "message": "bad",
        "stack": "Traceback\nValueError: bad",
    },
}


@pytest.mark.parametrize(
    "base,target,threshold,status,delta,pct,trend",
    [
        pytest.param(100, 100, 20, "unchanged", 0, 0, "equal", id="D01"),
        pytest.param(100, 110, 20, "unchanged", 10, 10, "within_threshold", id="D02"),
        pytest.param(100, 120, 20, "unchanged", 20, 20, "within_threshold", id="D03"),
        pytest.param(100, 120.001, 20, "changed", 20.001, 20.001, "slower", id="D04"),
        pytest.param(100, 150, 20, "changed", 50, 50, "slower", id="D05"),
        pytest.param(100, 60, 20, "unchanged", -40, -40, "faster", id="D06"),
        pytest.param(100, 115, 10, "changed", 15, 15, "slower", id="D07"),
        pytest.param(100, 150, 50, "unchanged", 50, 50, "within_threshold", id="D08"),
        pytest.param(0, 0, 20, "unchanged", 0, 0, "equal", id="D16"),
        pytest.param(0, 10, 20, "changed", 10, None, "from_zero", id="D17"),
        pytest.param(100, 0, 20, "unchanged", -100, -100, "faster", id="D18"),
    ],
)
def test_latency(pair, base, target, threshold, status, delta, pct, trend):
    result = pair({"latency_ms": base}, {"latency_ms": target}, threshold_pct=threshold)
    timing = result["latency"]
    assert result["status"] == status
    assert result["exact_match"] is (target == base)
    assert timing["delta_ms"] == delta and timing["delta_pct"] == pct
    assert timing["trend"] == trend
    assert timing["regressed"] is (status == "changed")
    assert result["reasons"] == (["latency_regressed"] if status == "changed" else [])


@pytest.mark.parametrize(
    "base,target,left,right,status,reasons",
    [
        pytest.param(False, True, {}, {}, "added", ["node_added"], id="D09"),
        pytest.param(True, False, {}, {}, "removed", ["node_removed"], id="D10"),
        pytest.param(True, True, {}, FAIL, "error", ["execution_error"], id="D11"),
        pytest.param(True, True, FAIL, {}, "changed", ["recovered"], id="D12"),
        pytest.param(True, True, FAIL, FAIL, "error", ["execution_error"], id="D13"),
        pytest.param(
            False, True, {}, FAIL, "error", ["node_added", "execution_error"], id="D14"
        ),
        pytest.param(True, False, FAIL, {}, "removed", ["node_removed"], id="D15"),
        pytest.param(True, True, {}, {"name": "New"}, "changed", ["renamed"], id="D19"),
    ],
)
def test_status_priority(pair, base, target, left, right, status, reasons):
    result = pair(left, right, base=base, target=target)
    assert result["status"] == status
    assert result["reasons"] == reasons
    assert (result["base"] is not None) == base
    assert (result["target"] is not None) == target
    assert not result["io_diff"]["output_changed"]
    if not (base and target):
        assert result["latency"]["delta_ms"] is result["latency"]["delta_pct"] is None
    if left == FAIL:
        assert result["base"]["error"] == FAIL["error"]
    if right == FAIL:
        assert result["target"]["error"] == FAIL["error"]


def test_D20_no_fuzzy_identity(run, node):
    from tracediff.engine import compare

    diff = compare(run(node("a", None, name="same")), run(node("b", None, name="same")))
    assert [(n["node_id"], n["status"]) for n in diff["nodes"]] == [
        ("a", "removed"),
        ("b", "added"),
    ]
