import pytest


@pytest.mark.parametrize(
    "a,b,expected",
    [
        pytest.param({"model": "A"}, {"model": "B"}, [("replace", "/model")], id="I01"),
        pytest.param({"a": 1}, {"a": 1, "b": 2}, [("add", "/b")], id="I02"),
        pytest.param({"a": 1, "b": 2}, {"a": 1}, [("remove", "/b")], id="I03"),
        pytest.param({"a": 1, "b": 2}, {"b": 2, "a": 1}, [], id="I04"),
        pytest.param({"a": {"b": 1}}, {"a": {"b": 2}}, [("replace", "/a/b")], id="I05"),
        pytest.param([1, 2], [1, 3], [("replace", "/1")], id="I06"),
        pytest.param([1, 2], [2, 1], [("replace", "/0"), ("replace", "/1")], id="I07"),
        pytest.param(None, None, [], id="I08"),
        pytest.param({"a": None}, {}, [("remove", "/a")], id="I09"),
        pytest.param(True, 1, [("replace", "")], id="I10"),
        pytest.param(1, 1.0, [], id="I11"),
        pytest.param("hello", "Hello", [("replace", "")], id="I12"),
        pytest.param("a\nb", "a\nc", [("replace", "")], id="I13"),
        pytest.param({"a/b": 1}, {"a/b": 2}, [("replace", "/a~1b")], id="I16"),
        pytest.param({"a~b": 1}, {"a~b": 2}, [("replace", "/a~0b")], id="I17"),
    ],
)
def test_json_ops(pair, a, b, expected):
    result = pair({"output": a}, {"output": b})
    ops = result["io_diff"]["output_ops"]
    assert [(op["op"], op["path"]) for op in ops] == expected
    assert result["status"] == ("changed" if expected else "unchanged")
    assert result["io_diff"]["output_changed"] is bool(expected)
    if isinstance(a, str):
        assert ops[0]["before"] == a and ops[0]["after"] == b
        assert ops[0]["lines"][-1] == {
            "op": "replace",
            "base": [a.count("\n"), a.count("\n") + 1],
            "target": [b.count("\n"), b.count("\n") + 1],
        }


def test_I14_input_only(pair):
    result = pair(right={"input": {"query": "world"}})
    assert result["reasons"] == ["input_changed"]
    assert not result["io_diff"]["output_changed"]
    assert result["io_diff"]["input_ops"][0]["path"] == "/query"


def test_I15_concurrent_reasons(pair):
    result = pair(right={"output": {"model": "B"}, "latency_ms": 150})
    assert result["reasons"] == ["output_changed", "latency_regressed"]
