"""A mask must survive a change of name, call frame or error destination."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

import pytest

from tracediff import compare, load_run, trace_node, trace_run
from tracediff.cli import main
from tracediff.report import gate


@pytest.mark.parametrize("origin", ["parent", "child", "tags", "output"])
@pytest.mark.parametrize("value", ["synthetic-marker", "xyz"])
def test_failure_crossing_sdk_boundaries(tmp_path, origin, value):
    tags = {"token": value} if origin == "tags" else {}
    with pytest.raises(ValueError, match=value):
        with trace_run("v", directory=tmp_path, strict=True, redact_keys=["account"]) as run:
            with trace_node("outer", tags=tags) as parent:
                if origin == "parent":
                    parent.set_input({"account": value})
                with trace_node("inner") as child:
                    if origin == "child":
                        child.set_input({"token": value})
                    if origin == "output":
                        child.set_output({"token": value})
                    raise ValueError("request rejected: " + value)
    assert value not in run.path.read_text()
    trace = load_run(run.path)
    assert trace["meta"]["status"] == "error"
    assert [r["error"]["type"] for r in trace["nodes"]] == ["ValueError", "ValueError"]
    assert gate(compare(trace, trace), "error")["failed"] == ["error"]


def test_concurrent_echoes_use_only_their_own_run_and_preserve_business_fields(tmp_path):
    value = "sample-marker"

    def work(i):
        with trace_node(f"worker-{i}") as span:
            span.set_input({"alias": value})
            assert span.set_output({"note": value, "price": i})["price"] == i

    with trace_run("v", directory=tmp_path, strict=True) as run, trace_node("parent") as root:
        root.set_input({"password": value})
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(copy_context().run, work, i) for i in range(12)]
            for f in futures:
                f.result(timeout=5)
    assert value not in run.path.read_text()
    workers = load_run(run.path)["nodes"][:-1]
    assert {n["output"]["price"] for n in workers} == set(range(12))
    assert all(n["capture_gaps"] == {"input": ["/alias"], "output": ["/note"]} for n in workers)
    with trace_run("other", directory=tmp_path, strict=True) as second:
        work(0)
    assert load_run(second.path)["nodes"][0]["output"]["note"] == value


def collect(tmp_path, source):
    entry = tmp_path / "sample.py"
    entry.write_text(source)
    assert main(["run", "--dir", str(tmp_path), "--io", "--io-limit", "1", str(entry)]) == 0
    (path,) = tmp_path.rglob("*.jsonl")
    assert "synthetic-marker" not in path.read_text()
    return {n["name"]: n for n in load_run(path)["nodes"]}


@pytest.mark.parametrize(
    "body",
    [
        """def work(token, fail):
    if fail: raise LookupError("echo " + token)
work("first", False)
def job(): work("synthetic-marker", True)""",
        """def work(): return {"token": "synthetic-marker"}
def job(): raise LookupError("echo " + work()["token"])""",
        """def work(data): raise LookupError("echo " + data[-1]["token"])
def job(): work([0] * 1000 + [{"token":"synthetic-marker"}])""",
    ],
)
def test_profiler_failure_with_incomplete_inputs_or_masked_return(tmp_path, body):
    rows = collect(tmp_path, body + "\ntry: job()\nexcept LookupError: pass\n")
    assert rows["job"]["error"]["type"] == "LookupError"
    assert rows["sample.py"]["status"] == "ok"


def test_profiler_does_not_republish_credentials_under_a_different_argument_name(tmp_path):
    rows = collect(
        tmp_path,
        """def forward(token): return echo(token)
def echo(item): return {"echo": item, "count": 42}
forward("synthetic-marker")
""",
    )
    echo = rows["echo"]
    assert echo["capture_gaps"] == {"input": ["/item"], "output": ["/echo"]}
    assert echo["output"]["count"] == 42


def test_later_independent_error_remains_diagnosable_after_sampling(tmp_path):
    rows = collect(
        tmp_path,
        """def work(n): return n * 2
for i in range(4): work(i)
def job(): raise ValueError("plain error")
try: job()
except ValueError: pass
""",
    )
    assert rows["job"]["error"]["message"] == "plain error"


def test_oversized_container_cannot_expose_skipped_tail_via_error(tmp_path):
    with trace_run("v", directory=tmp_path, strict=True, max_chars=64) as run:
        with trace_node("step") as span:
            span.set_input({"large": "x" * 256, "more": "y" * 125, "token": "synthetic-marker"})
            span.mark_error(LookupError("echo synthetic-marker"))
    row = load_run(run.path)["nodes"][0]
    assert "synthetic-marker" not in json.dumps(row)
    assert row["error"]["type"] == "LookupError"


@pytest.mark.parametrize("kind", [KeyError, ValueError])
def test_builtin_error_arguments_are_redacted_before_quote_escaping(tmp_path, kind):
    value = "sample\nsynthetic-marker"
    with trace_run("v", directory=tmp_path, strict=True) as run, trace_node("request") as span:
        span.set_input({"token": value})
        span.mark_error(kind(value) if kind is KeyError else kind("bad", value))
    assert "synthetic-marker" not in run.path.read_text()
    assert "[REDACTED]" in load_run(run.path)["nodes"][0]["error"]["message"]


def test_international_redact_keys_do_not_hide_unrelated_business_edits(tmp_path):
    def capture(price):
        with trace_run(
            "v", directory=tmp_path, strict=True, redact_keys=["客户姓名", "甲方ID"]
        ) as run:
            with trace_node("price") as span:
                span.set_output(
                    {
                        "客户姓名": "synthetic-marker",
                        "甲方ID": "synthetic-marker",
                        "乙方ID": 5,
                        "商品价格": price,
                    }
                )
        assert "synthetic-marker" not in run.path.read_text()
        return load_run(run.path)

    a, b = capture(30), capture(50)
    assert a["nodes"][0]["capture_gaps"] == {"output": ["/客户姓名", "/甲方ID"]}
    assert compare(a, b)["nodes"][0]["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/商品价格", "before": 30, "after": 50}
    ]


def test_incomplete_container_tail_never_exposes_error_text(tmp_path):
    with trace_run("v", directory=tmp_path, strict=True) as run, trace_node("work") as span:
        span.set_input([0] * 1000 + [{"token": "synthetic-marker"}])
        span.mark_error(ValueError("echo synthetic-marker"))
    assert "synthetic-marker" not in run.path.read_text()
    assert load_run(run.path)["nodes"][0]["error"]["message"] == "[omitted]"
