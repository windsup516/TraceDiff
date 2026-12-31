"""Rules that keep the same engine useful on noisy applications and CI."""

import json
from copy import deepcopy

import pytest


def test_min_delta_is_second_gate(pair):
    n = pair({"latency_ms": 0.02}, {"latency_ms": 0.04}, min_delta_ms=1)
    assert n["latency"]["delta_pct"] == 100 and n["status"] == "unchanged"


def test_ignore_is_scoped_and_visible(pair):
    a = {"items": [{"t": 10, "n": 1}], "nonce": 1}
    b = {"items": [{"t": 12, "n": 2}], "nonce": 2}
    n = pair(
        {"input": a, "output": a},
        {"input": b, "output": b},
        ignore=["/output/items/*/t", "/output/nonce"],
    )
    assert [op["path"] for op in n["io_diff"]["output_ops"]] == ["/items/0/n"]
    assert len(n["io_diff"]["input_ops"]) == 3
    assert n["io_diff"]["ignored"] == ["/output/items/0/t", "/output/nonce"]
    assert n["target"]["output"] == b


def test_ignore_only_is_not_exact_match(pair):
    n = pair(right={"output": {"model": "B"}}, ignore=["/output/model"])
    assert not n["exact_match"] and n["status"] == "unchanged"


def test_does_not_mutate_arguments(node, run):
    from tracediff.engine import compare

    a = run(node("A", None), node("B", "A", output={"a": 2, "b": 1}))
    b = run(node("B", None, output={"a": 3, "x": 1}))
    orig = deepcopy((a, b))
    compare(a, b)
    assert orig == (a, b)


def test_report_is_json_serializable(pair):
    n = pair(right={"output": {"model": "B"}})
    assert n == json.loads(json.dumps(n, allow_nan=False))


@pytest.mark.parametrize("threshold", [-1, True, None, float("inf"), float("nan")])
def test_invalid_threshold(pair, threshold):
    from tracediff.engine import TraceError

    with pytest.raises(TraceError) as err:
        pair(threshold_pct=threshold)
    assert err.value.code == "INVALID_THRESHOLD"


@pytest.mark.parametrize("path", ["no", "/other", "/output/~3", "/*", 3])
def test_invalid_ignore_path(pair, path):
    from tracediff.engine import TraceError

    with pytest.raises(TraceError):
        pair(ignore=[path])


def test_time_precision_is_not_float_threshold(pair):
    assert pair({"latency_ms": 0.1}, {"latency_ms": 0.12})["status"] == "unchanged"


def test_stats_nearest_rank_and_grouping(run, node):
    from tracediff.engine import trends

    def make(v, i, ms):
        return run(
            node("work", None, latency_ms=ms),
            duration_ms=ms,
            version=v,
            run_id=f"{v}{i}",
        )

    left = [make("a", i, i) for i in range(1, 21)]
    right = [make("b", i, i * 2) for i in range(1, 21)]
    result = trends(left, right)
    assert result["overall"]["base"] == {"n": 20, "p50": 10, "p95": 19, "errors": 0}
    assert result["overall"]["target"]["p95"] == 38
    assert result["nodes"][0]["p50"]["delta_pct"] == 100
    assert result["nodes"][0]["signal"] == "regression"


def test_small_samples_and_inconsistent_cases(run):
    from tracediff.engine import TraceError, trends

    a = [run(duration_ms=100)]
    b = [run(run_id="b", version="v2", duration_ms=400)]
    assert trends(a, b)["overall"]["signal"] == "insufficient"
    with pytest.raises(TraceError) as err:
        trends(a, [run(case_id="different")])
    assert err.value.code == "CASE_MISMATCH"


def test_trends_rejects_same_version_even_with_distinct_run_ids(run):
    from tracediff.engine import TraceError, trends

    with pytest.raises(TraceError) as exc:
        trends([run(run_id="one")], [run(run_id="two")])
    assert exc.value.code == "SAME_VERSION"


def test_trends_rejects_the_same_observations_under_different_labels(run):
    from tracediff.engine import TraceError, trends

    a = [run(run_id="first"), run(run_id="shared")]
    b = [run(version="v2", run_id="second"), run(version="v2", run_id="shared")]
    with pytest.raises(TraceError) as exc:
        trends(a, b)
    assert exc.value.code == "DUPLICATE_RUN_ID"
