"""Replay events with a controlled clock, independently of the coverage tracer."""

import dis
from types import SimpleNamespace

import pytest

from tracediff.profiling import runner
from tracediff.profiling.sources import SourceIndex

SOURCE = """def invoice(region):
    return region

def price(amount):
    return amount * 2

def stream(label):
    yield label
    return None

def fail():
    raise ValueError("unavailable")
"""


@pytest.fixture
def replay(tmp_path, monkeypatch):
    entry = tmp_path / "cart.py"
    entry.write_text(SOURCE)
    index = SourceIndex(entry)
    functions = {}
    exec(compile(SOURCE, str(entry), "exec"), functions)
    observer = runner.Profiler(index, with_io=True, lines=True, io_limit=1)
    now = 0
    monkeypatch.setattr(runner, "time", SimpleNamespace(perf_counter_ns=lambda: now))

    def frame(name, **values):
        code = functions[name].__code__
        return SimpleNamespace(
            f_code=code,
            f_lasti=0,
            f_lineno=code.co_firstlineno + 1,
            f_locals=values,
            f_trace_opcodes=False,
        )

    def event(ms, target, name, arg=None):
        nonlocal now
        now = ms * 1_000_000
        return observer(target, name, arg)

    def row(name):
        step = observer.stats["cart.py::" + name]
        return step.emit({}, list(step.parents), True)

    return frame, event, row, observer


def test_exclusive_inclusive_and_line_totals_exclude_trace_and_child_work(replay):
    frame, event, row, observer = replay
    parent = frame("invoice", region="west")
    first = frame("price", amount=10)
    second = frame("price", amount=40)
    assert event(0, parent, "call") is observer
    event(1, parent, "line")
    event(3, first, "call")
    event(4, first, "line")
    event(8, first, "return", 20)
    event(10, second, "call")
    event(11, second, "line")
    event(17, second, "return", 80)
    event(20, parent, "return", {"amount": 100, "unit": "credits"})
    assert not observer.stack
    invoice, price = row("invoice"), row("price")
    assert invoice["input"] == {"region": "west"}
    assert invoice["output"] == {"amount": 100, "unit": "credits"}
    assert invoice["latency_ms"] == 20
    assert invoice["profile"]["self_ms"] == 8
    assert invoice["profile"]["line_metrics"] == [[2, 1, 7000]]
    assert price["parent_id"] == invoice["node_id"]
    assert price["profile"]["callers"] == {invoice["node_id"]: 2}
    assert price["profile"]["call_us"] == [5000, 7000]
    assert price["profile"]["line_metrics"] == [[5, 2, 10000]]
    assert price["profile"]["mean_ms"] == 6
    assert price["profile"]["max_ms"] == 7 and price["profile"]["max_call"] == 2
    assert price["profile"]["io_count"] == 1
    assert price["input"] == {"amount": 10} and price["output"] == 20
    assert price["capture_warnings"] == ["SAMPLED_IO"]


def test_nested_recursion_does_not_double_count_wall_time(replay):
    frame, event, row, _ = replay
    outer = frame("price", amount=2)
    inner = frame("price", amount=1)
    event(0, outer, "call")
    event(2, inner, "call")
    event(5, inner, "return", 2)
    event(7, outer, "return", 4)
    price = row("price")
    assert price["latency_ms"] == price["profile"]["self_ms"] == 7
    assert price["profile"]["intervals"] == [[0, 7000]]
    assert price["profile"]["call_us"] == [7000, 3000]
    assert price["profile"]["mean_ms"] == 5


def test_waiting_between_yields_is_not_charged_to_the_iterator(replay):
    frame, event, row, observer = replay
    stream = frame("stream", label="invoice")
    ops = list(dis.get_instructions(stream.f_code))
    event(0, stream, "call")
    stream.f_lasti = next(op.offset for op in ops if op.opname == "YIELD_VALUE")
    event(5, stream, "return", "invoice")
    assert not observer.stack and "frame" not in observer.suspended[id(stream)]
    event(100, stream, "call")
    stream.f_lasti = next(op.offset for op in ops if op.opname.startswith("RETURN"))
    event(102, stream, "return")
    assert not observer.stack and not observer.suspended
    emitted = row("stream")
    assert emitted["profile"]["calls"] == 1
    assert emitted["profile"]["call_us"] == [7000]
    assert emitted["profile"]["intervals"] == [[0, 5000], [100000, 2000]]
    assert emitted["latency_ms"] == 7
    assert emitted["capture_warnings"] == ["GENERATOR_OUTPUT_OMITTED"]


def test_unmatched_reraise_is_ignored_and_a_real_failure_preserves_type(replay):
    frame, event, row, observer = replay
    failed = frame("fail")
    event(1, failed, "call")
    handled = ValueError("handled")
    event(2, failed, "exception", (type(handled), handled, None))
    observer._reraised(frame("invoice").f_code, 0, LookupError("other frame"))
    assert observer.stack[-1]["exception"]["type"] == "ValueError"
    observer._reraised(failed.f_code, 0, ArithmeticError("real"))
    failed.f_lasti = next(
        op.offset for op in dis.get_instructions(failed.f_code) if op.opname == "RAISE_VARARGS"
    )
    event(3, failed, "return")
    assert row("fail")["error"]["type"] == "ArithmeticError"
    assert row("fail")["status"] == "error"
    assert row("fail")["output"] is None


def test_beyond_budget_never_reads_locals_or_consumes_custom_containers(replay):
    frame, event, row, _ = replay

    class Unobserved:
        f_code = frame("price").f_code

        @property
        def f_locals(self):
            raise AssertionError("sample budget exhausted")

    class Lazy(list):
        def __iter__(self):
            raise AssertionError("application iterator consumed")

        def __len__(self):
            raise AssertionError("application length invoked")

    first = frame("price", amount=1)
    event(0, first, "call")
    event(1, first, "return", 2)
    tail = Unobserved()
    event(2, tail, "call")
    event(3, tail, "return", Lazy(["do not access"]))
    assert row("price")["output"] == 2
    assert row("price")["profile"]["calls"] == 2
