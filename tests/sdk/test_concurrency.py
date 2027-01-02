"""Lifecycle checks with explicit synchronization, not timing-sensitive sleeps."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context

import pytest

from tracediff import TraceError, load_run, trace_node, trace_run
from tracediff.sdk.serializer import Snapshot


@pytest.fixture
def inspected(monkeypatch):
    # Observe actual snapshots, independently of the supported payload types.
    seen = []
    take = Snapshot.take

    def observe(self, value, field=None):
        if value is payload or (type(value) is dict and value.get("data") is payload):
            seen.append(field)
        return take(self, value, field)

    payload = [7]
    monkeypatch.setattr(Snapshot, "take", observe)
    return payload, seen


def test_copied_context_does_not_capture_after_publication(tmp_path, inspected):
    waiting = threading.Event()
    owner = threading.get_ident()
    payload, seen = inspected

    @trace_node("late")
    def work(data):
        return data

    with ThreadPoolExecutor(max_workers=1) as pool:
        with ExitStack() as locks, trace_run("v", directory=tmp_path, strict=True) as run:
            with trace_node("ready"):
                pass
            lock = run.writer.lock

            class NotifyingLock:
                def __enter__(self):
                    if threading.get_ident() != owner:
                        waiting.set()
                    return lock.__enter__()

                def __exit__(self, *exc):
                    return lock.__exit__(*exc)

            run.writer.lock = NotifyingLock()
            # Hold admission until the owner has finalized its run.
            locks.enter_context(lock)
            future = pool.submit(copy_context().run, work, payload)
            assert waiting.wait(5)
        assert future.result(timeout=5) is payload
    assert not seen
    assert run.pending == 0 and run.published
    assert [n["node_id"] for n in load_run(run.path)["nodes"]] == ["ready"]


def test_joined_threads_share_parent_without_losing_rows(tmp_path):
    def work(i):
        with trace_node(f"task-{i}") as span:
            return span.set_output(i * 2)

    with trace_run("v", directory=tmp_path, strict=True) as run, trace_node("parent"):
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = [pool.submit(copy_context().run, work, i) for i in range(72)]
            assert [f.result(timeout=5) for f in jobs] == [i * 2 for i in range(72)]
    nodes = load_run(run.path)["nodes"]
    assert len(nodes) == 73 and run.pending == 0
    assert {n["output"] for n in nodes if n["parent_id"] == "parent"} == set(range(0, 144, 2))


@pytest.mark.parametrize("strict", [True, False])
def test_unjoined_task_aborts_the_run_without_swallowing_cancellation(tmp_path, strict):
    async def check():
        started = asyncio.Event()

        async def work():
            with trace_node("late"):
                started.set()
                await asyncio.Event().wait()

        failure = (
            pytest.raises(TraceError, match="unfinished nodes")
            if strict
            else pytest.warns(RuntimeWarning, match="UNFINISHED_NODES")
        )
        with failure, trace_run("v", directory=tmp_path, strict=strict) as run:
            task = asyncio.create_task(work())
            await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not run.published and run.pending == 0
        assert not list(tmp_path.rglob("*.jsonl")) and not list(tmp_path.rglob("*.tmp"))

    asyncio.run(check())


def test_in_flight_span_does_not_inspect_result_after_run_aborts(tmp_path, inspected):
    payload, seen = inspected

    async def check():
        started, finish = asyncio.Event(), asyncio.Event()
        data = payload

        @trace_node("late")
        async def work():
            started.set()
            await finish.wait()
            return data

        with (
            pytest.warns(RuntimeWarning, match="UNFINISHED_NODES"),
            trace_run("v", directory=tmp_path) as run,
        ):
            task = asyncio.create_task(work())
            await asyncio.wait_for(started.wait(), timeout=5)
        finish.set()
        assert await task is data
        assert run.pending == 0 and not run.published
        assert not seen
        assert not list(tmp_path.rglob("*.jsonl")) and not list(tmp_path.rglob("*.tmp"))

    asyncio.run(check())


@pytest.mark.parametrize("stall", [False, True])
def test_partial_record_writes_never_publish_a_damaged_trace(tmp_path, stall):
    class Sink:
        def __init__(self, stream):
            self.stream = stream

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def write(self, chunk):
            if stall and self.stream.tell():
                return 0
            return self.stream.write(chunk[:23])

    with ExitStack() as stack:
        if stall:
            stack.enter_context(pytest.raises(OSError))
        run = stack.enter_context(trace_run("v", directory=tmp_path, strict=True))
        run.writer.stream = Sink(run.writer.stream)
        with trace_node("work") as span:
            span.set_output(19)
    assert not list(tmp_path.rglob("*.tmp"))
    if stall:
        assert not run.published and not run.path.exists()
    else:
        assert load_run(run.path)["nodes"][0]["output"] == 19


def test_joined_cancellation_marks_only_cancelled_node(tmp_path):
    async def check():
        started = asyncio.Event()

        @trace_node("cancelled")
        async def work():
            started.set()
            await asyncio.Event().wait()

        with trace_run("v", directory=tmp_path, strict=True) as run, trace_node("owner"):
            task = asyncio.create_task(work())
            await asyncio.wait_for(started.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with trace_node("finished") as span:
                span.set_output(42)
        assert run.pending == 0
        trace = load_run(run.path)
        assert trace["meta"]["status"] == "ok"
        failed, finished, owner = trace["nodes"]
        assert failed["error"]["type"] == "CancelledError"
        assert finished["output"] == 42
        assert failed["parent_id"] == finished["parent_id"] == owner["node_id"]

    asyncio.run(check())


def test_disabled_context_does_not_block_another_worker_after_admission(tmp_path):
    with trace_run("v", directory=tmp_path, strict=True) as run, trace_node("outer"):
        saved = copy_context()
    assert run.published

    def late():
        with trace_node("closed") as span:
            assert span.snapshot is None
            return 11

    assert saved.run(late) == 11
    assert [n["node_id"] for n in load_run(run.path)["nodes"]] == ["outer"]
    assert len(list(tmp_path.rglob("*.jsonl"))) == 1


def test_completed_node_stops_inspecting_late_values_inside_open_run(tmp_path, inspected):
    payload, seen = inspected
    with trace_run("v", directory=tmp_path, strict=True) as run:
        with trace_node("early") as span:
            span.set_input(1)
            span.set_output(2)
        assert span.set_input(payload) is payload
        assert span.set_output(payload) is payload
        span.mark_error(ValueError("too late"))
        assert not seen
        assert (span.input, span.output) == (1, 2)
        with trace_node("next"):
            pass
    early, after = load_run(run.path)["nodes"]
    assert early["output"] == 2 and early["status"] == after["status"] == "ok"
