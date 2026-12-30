import json

import pytest

from tracediff import TraceError, compare, load_run, trace_node, trace_run, trends
from tracediff.demo.generator import dump_run


@pytest.mark.parametrize(
    "fields,code",
    [
        ({"status": "success"}, "INVALID_STATUS"),
        ({"node_id": " "}, "INVALID_NODE_ID"),
        ({"error": {"stack": "invalid"}}, "INVALID_ERROR"),
        ({"status": "error", "output": None, "error": {"type": "Error"}}, "INVALID_ERROR"),
        ({"input": float("nan")}, "INVALID_JSON_VALUE"),
        ({"input": {3: "bad"}}, "INVALID_JSON_VALUE"),
        ({"input": "\ud800"}, "INVALID_UNICODE"),
        ({"parent_id": 1}, "INVALID_PARENT"),
        ({"depends_on": "abc"}, "INVALID_PARENT"),
        ({"depends_on": ["q", "q"]}, "DUPLICATE_PARENT"),
        ({"tags": []}, "INVALID_TAGS"),
        ({"capture_warnings": "invalid"}, "INVALID_CAPTURE_WARNINGS"),
        ({"start_us": -1}, "INVALID_START"),
    ],
)
def test_schema_fields(run, node, fields, code):
    n = node("x", None)
    n.update(fields)
    with pytest.raises(TraceError) as e:
        compare(run(), run(n))
    assert e.value.code == code


@pytest.mark.parametrize("text", ['{"key":1,"key":2}', "[]", '{"answer":NaN}', ""])
def test_nonstandard_jsonl(tmp_path, text):
    path = tmp_path / "r.jsonl"
    path.write_text(text)
    with pytest.raises(TraceError):
        load_run(path)


def test_exact_line_endings(pair):
    io = pair({"output": "a\nb\n"}, {"output": "a\nb"})["io_diff"]
    assert io["output_ops"][0]["lines"][-1]["base"] == [1, 2]


def test_very_long_text_falls_back(pair):
    lines = pair({"output": "a\n" * 1100}, {"output": "a\n" * 1099})["io_diff"]["output_ops"][0][
        "lines"
    ]
    assert lines == [{"op": "replace", "base": [0, 1100], "target": [0, 1099]}]


def test_truncated_ops_and_complete_payload(run, node):
    a = run(node("x", None, output=[1] * 6000))
    b = run(node("x", None, output=[2] * 6000))
    d = compare(a, b)
    assert "OPS_TRUNCATED" in d["warnings"]
    assert len(d["nodes"][0]["io_diff"]["output_ops"]) == 5000
    assert len(d["nodes"][0]["target"]["output"]) == 6000


def test_bad_timestamp_and_nested_payload(run, node):
    with pytest.raises(TraceError) as exc:
        compare(run(), run(started_at="bad"))
    assert exc.value.code == "INVALID_TIMESTAMP"
    payload = None
    for _ in range(65):
        payload = [payload]
    with pytest.raises(TraceError) as exc:
        compare(run(), run(node("x", None, input=payload)))
    assert exc.value.code == "NESTING_LIMIT"


def test_watch_not_regression(run):
    a = [run(duration_ms=100, run_id=str(i)) for i in range(5)]
    b = [run(duration_ms=200 if i == 4 else 100, run_id=str(i + 5), version="v2") for i in range(5)]
    assert trends(a, b)["overall"]["signal"] == "watch"
    for invalid in ([a[0], a[0]], [], [a[0], b[0]]):
        with pytest.raises(TraceError):
            trends(invalid, b)


def test_atomic_incomplete_is_not_published(tmp_path):
    with pytest.raises(TraceError):
        with trace_run("v", directory=tmp_path, strict=True):
            with trace_node("test", version="different"):
                pass
    assert not list(tmp_path.rglob("*.tmp"))
    assert not list(tmp_path.rglob("*.jsonl"))


def test_sdk_yields_require_explicit_context():
    with pytest.raises(TypeError):

        @trace_node("not_supported")
        def generator():
            yield 1


def test_large_label_and_missing_field(run, node, tmp_path):
    path = tmp_path / "a.jsonl"
    data = run(node("x", None))
    del data["nodes"][0]["parent_id"]
    path.write_text(dump_run(data))
    with pytest.raises(TraceError) as exc:
        load_run(path)
    assert exc.value.code == "MISSING_FIELD"
    path.write_text(json.dumps(run(case_id="x" * 513)["meta"]))
    with pytest.raises(TraceError) as exc:
        load_run(path)
    assert exc.value.code == "INVALID_IDENTITY"
