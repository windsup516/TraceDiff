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


@pytest.mark.parametrize("origin", ["token", "options"])
def test_sampled_tail_is_not_republished_by_child_or_parent(tmp_path, origin):
    rows = collect(
        tmp_path,
        f"""def echo(text):
    return {{"note": text, "qty": 30}}
def transmit({origin}, send):
    if send:
        return echo({"token" if origin == "token" else 'options["token"]'})
    return 4
def batch():
    transmit(None, False)
    return transmit({'"/synthetic-marker"' if origin == "token" else '{"token":"synthetic-marker"}'}, True)
batch()
def real_business(value):
    return value
real_business("still observable")
""",
    )
    assert rows["transmit"]["output"] == 4
    assert rows["echo"]["capture_gaps"] == {"input": ["/text"], "output": ["/note"]}
    assert rows["batch"]["output"] == {"note": "[REDACTED]", "qty": 30}
    assert rows["real_business"]["output"] == "still observable"


def test_numeric_tail_does_not_hide_real_labels_or_sibling_drift(tmp_path):
    rows = collect(
        tmp_path,
        """def square(n): return n * n
def describe(label): return "label: " + label
def batch(region):
    amount = sum(square(n) for n in range(5))
    return {"amount": amount, "unit": "credits", "receipt": describe("checkout")}
def independent(label): return label + " confirmed"
batch("Beijing")
independent("credits")
""",
    )
    assert rows["square"]["profile"]["io_count"] == 1
    assert rows["square"]["profile"]["calls"] == 5
    assert rows["batch"]["input"] == {"region": "Beijing"}
    assert rows["batch"]["output"] == {
        "amount": 30,
        "unit": "credits",
        "receipt": "label: checkout",
    }
    assert rows["describe"]["input"] == {"label": "checkout"}
    assert rows["independent"]["output"] == "credits confirmed"


@pytest.mark.parametrize("nested", [False, True])
def test_unsampled_string_return_forwarded_outside_its_stack_stays_private(tmp_path, nested):
    source = """def get(data): return data["token"]
def echo(label): return label
get({"token": "earlier-marker"})
"""
    if nested:
        source += """def job(region):
    return echo(get({"token": "synthetic-marker"}))
job("Beijing")
"""
    else:
        source += 'echo(get({"token": "synthetic-marker"}))\n'
    rows = collect(tmp_path, source + 'def normal(s): return s\nnormal("ordinary text")\n')
    assert rows["get"]["profile"]["io_count"] == 1
    assert rows["echo"]["capture_gaps"] == {"input": ["/label"], "output": [""]}
    if nested:
        assert rows["job"]["input"] == {"region": "Beijing"}
        assert rows["job"]["capture_gaps"] == {"output": [""]}
    assert rows["normal"]["output"] == "ordinary text"


@pytest.mark.parametrize(
    "shape",
    [
        "list(range(129))",
        "tuple(range(1000))",
        "[[0] * 16 for _ in range(90)]",
        "{str(n): [n, False, 0.25, None] for n in range(300)}",
    ],
)
def test_unsampled_numeric_containers_do_not_mask_unrelated_text(tmp_path, shape):
    rows = collect(
        tmp_path,
        f"""def series(data): return data
def render(unit): return 'total: ' + unit
def fail(): raise LookupError("missing product")
series(None)
series({shape})
render("credits")
try: fail()
except LookupError: pass
""",
    )
    assert rows["series"]["profile"]["io_count"] == 1
    assert rows["render"]["input"] == {"unit": "credits"}
    assert rows["render"]["output"] == "total: credits"
    assert rows["fail"]["error"]["message"] == "missing product"


def test_late_forwarded_text_in_a_cyclic_container_masks_only_the_echo(tmp_path):
    rows = collect(
        tmp_path,
        """def series(data): return data
def forward(text): return {"value": text, "amount": 42}
def label(note): return note
series(None)
batch = [0] * 300
batch.extend([batch, {"token": "synthetic-marker"}])
forward(series(batch)[-1]["token"])
label("unrelated business label")
""",
    )
    assert rows["forward"]["output"] == {"value": "[REDACTED]", "amount": 42}
    assert rows["forward"]["capture_gaps"] == {"input": ["/text"], "output": ["/value"]}
    assert rows["label"]["output"] == "unrelated business label"


def test_oversize_unsampled_return_preserves_numbers_but_not_unknown_text(tmp_path):
    rows = collect(
        tmp_path,
        """def build(data): return data
def render(note): return {"note": note, "quantity": 23}
build(None)
render(build([0] * 20000 + ["synthetic-marker"])[-1])
""",
    )
    assert rows["render"]["output"] == {"note": "[REDACTED]", "quantity": 23}
    assert rows["render"]["capture_gaps"]["output"] == ["/note"]


@pytest.mark.parametrize("word", ["x", "ok", "tag"])
def test_short_mask_matches_whole_fields_but_not_unrelated_words(tmp_path, word):
    with trace_run("v", directory=tmp_path, strict=True) as run:
        with trace_node("source") as source:
            source.set_input({"token": word})
        with trace_node("target") as target:
            target.set_output({"echo": word, "normal": "prefix-" + word + "-suffix"})
    row = load_run(run.path)["nodes"][-1]
    assert row["output"]["echo"] == "[REDACTED]"
    assert row["output"]["normal"] == "prefix-" + word + "-suffix"
    assert row["capture_gaps"] == {"output": ["/echo"]}


@pytest.mark.parametrize("n", [301, 20001])
def test_unobserved_middle_of_a_return_cannot_reappear_in_next_node(tmp_path, n):
    rows = collect(
        tmp_path,
        f"""def build(data): return data
def render(note): return {{"note": note, "quantity": 23}}
build(None)
data = [0] * {n}
data[{n // 2}] = "synthetic-marker"
render(build(data)[{n // 2}])
""",
    )
    assert rows["render"]["output"] == {"note": "[REDACTED]", "quantity": 23}
    assert rows["render"]["capture_gaps"]["output"] == ["/note"]
