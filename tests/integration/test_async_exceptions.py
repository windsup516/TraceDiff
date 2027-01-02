"""An event loop may consume a task failure without failing the entire script."""

import sys

import pytest

from tracediff import compare, load_run
from tracediff.cli import main
from tracediff.report import gate

MODES = [(), ("--lines",), *([("--hits",)] if hasattr(sys, "monitoring") else [])]


def record(tmp_path, source, flags):
    entry = tmp_path / "job.py"
    entry.write_text(source)
    assert main(["run", "--dir", str(tmp_path), "--io", *flags, str(entry)]) == 0
    (path,) = tmp_path.rglob("*.jsonl")
    run = load_run(path)
    assert run["meta"]["status"] == "ok"
    return {n["name"]: n for n in run["nodes"]}, gate(compare(run, run), "error")


@pytest.mark.parametrize("flags", MODES)
@pytest.mark.parametrize(
    "cleanup", ["await asyncio.sleep(0)", "await done()", "await asyncio.sleep(.001)"]
)
def test_async_cleanup_does_not_erase_a_propagating_failure(tmp_path, flags, cleanup):
    source = (
        "import asyncio\n"
        "async def done(): return None\n"
        "async def job():\n"
        "    try:\n"
        "        raise LookupError('expired')\n"
        "    finally:\n"
        f"        {cleanup}\n"
        "async def main():\n"
        "    try: await job()\n"
        "    except LookupError: return 42\n"
        "assert asyncio.run(main()) == 42\n"
    )
    rows, policy = record(tmp_path, source, flags)
    assert rows["job"]["status"] == "error"
    assert rows["job"]["error"]["type"] == "LookupError"
    assert rows["job"]["profile"]["calls"] == 1
    assert rows["main"]["status"] == "ok" and rows["main"]["output"] == 42
    assert policy["failed"] == ["error"]


@pytest.mark.parametrize("flags", MODES)
def test_cancelled_task_can_await_cleanup_before_propagation(tmp_path, flags):
    source = """import asyncio
async def job():
    try:
        await asyncio.Event().wait()
    finally:
        await asyncio.sleep(0)
async def main():
    task = asyncio.create_task(job())
    await asyncio.sleep(0)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        return "cancelled"
assert asyncio.run(main()) == "cancelled"
"""
    rows, policy = record(tmp_path, source, flags)
    assert rows["job"]["status"] == "error"
    assert rows["job"]["error"]["type"] == "CancelledError"
    assert rows["job"]["profile"]["calls"] == 1
    assert rows["main"]["status"] == "ok"
    assert policy["failed"] == ["error"]


@pytest.mark.parametrize("flags", MODES)
def test_handled_error_and_explicit_return_after_await_are_not_failures(tmp_path, flags):
    source = """import asyncio
async def job():
    try:
        raise LookupError('expected')
    except LookupError:
        await asyncio.sleep(0)
        return None
async def retry():
    try:
        raise ArithmeticError()
    except ArithmeticError:
        await asyncio.sleep(0)
        raise SystemExit(0)
assert asyncio.run(job()) is None
asyncio.run(retry())
"""
    rows, policy = record(tmp_path, source, flags)
    assert all(n["status"] == "ok" for n in rows.values())
    assert not policy["failed"]


def test_async_cleanup_replacement_exception_wins(tmp_path):
    source = """import asyncio
async def job():
    try: raise LookupError()
    finally:
        await asyncio.sleep(0)
        raise ValueError('replacement')
try: asyncio.run(job())
except ValueError: pass
"""
    rows, policy = record(tmp_path, source, ())
    assert rows["job"]["error"]["type"] == "ValueError"
    assert policy["failed"] == ["error"]


def test_yield_in_finally_keeps_exception_on_resume(tmp_path):
    rows, policy = record(
        tmp_path,
        """def stream():
    try: raise ValueError("bad")
    finally: yield "cleanup"
it = stream()
assert next(it) == "cleanup"
try: next(it)
except ValueError: pass
""",
        (),
    )
    assert rows["stream"]["status"] == "error"
    assert rows["stream"]["error"]["type"] == "ValueError"
    assert policy["failed"] == ["error"]


def test_generator_can_handle_throw_and_yield_again_at_the_same_location(tmp_path):
    rows, policy = record(
        tmp_path,
        """def stream():
    while True:
        try: yield None
        except ValueError: continue
it = stream()
next(it)
it.throw(ValueError("handled"))
it.close()
""",
        (),
    )
    assert rows["stream"]["profile"]["calls"] == 1
    assert rows["stream"]["status"] == "ok"
    assert not policy["failed"]


def test_exception_bubbles_through_await_not_a_suspended_call(tmp_path):
    rows, policy = record(
        tmp_path,
        """import asyncio
async def fail():
    await asyncio.sleep(0)
    raise LookupError("missing")
async def wrapper():
    return await fail()
try: asyncio.run(wrapper())
except LookupError: pass
""",
        (),
    )
    assert rows["wrapper"]["status"] == "error"
    assert rows["wrapper"]["error"]["type"] == "LookupError"
    assert "SUSPENDED" not in rows["wrapper"].get("capture_warnings", [])
    assert policy["failed"] == ["error"]


@pytest.mark.parametrize("flags", MODES)
def test_unhandled_throw_is_a_failed_generator_not_a_suspended_frame(tmp_path, flags):
    rows, policy = record(
        tmp_path,
        """def stream():
    yield None

it = stream()
next(it)
try: it.throw(LookupError('fail'))
except LookupError: pass
""",
        flags,
    )
    assert rows["stream"]["status"] == "error"
    assert rows["stream"]["error"]["type"] == "LookupError"
    assert "SUSPENDED" not in rows["stream"].get("capture_warnings", [])
    assert policy["failed"] == ["error"]


def test_control_flow_during_cleanup_does_not_become_a_failure(tmp_path):
    rows, policy = record(
        tmp_path,
        """import asyncio
async def job():
    try:
        raise SystemExit(0)
    finally:
        await asyncio.sleep(0)
asyncio.run(job())
""",
        (),
    )
    assert all(n["status"] == "ok" for n in rows.values())
    assert not policy["failed"]


def test_active_failure_is_not_inherited_by_an_unrelated_generator(tmp_path):
    rows, policy = record(
        tmp_path,
        """def numbers():
    yield None
    yield 3
it = numbers()
next(it)
try: raise LookupError("handled")
except LookupError:
    assert next(it) == 3
it.close()
""",
        (),
    )
    assert rows["numbers"]["profile"]["calls"] == 1
    assert rows["numbers"]["status"] == "ok"
    assert not policy["failed"]


@pytest.mark.parametrize("flags", MODES)
@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        ("except KeyError: pass", "RuntimeError"),
        ("except ValueError: pass", "KeyError"),
        ("except KeyError: raise", "KeyError"),
        ("except KeyError: raise ValueError('replacement')", "ValueError"),
        ("except KeyError: pass\n        raise", "RuntimeError"),
        (
            "except KeyError:\n            try: raise OSError()\n            except OSError: pass",
            "RuntimeError",
        ),
    ],
)
def test_cleanup_reports_the_exception_that_escapes_even_without_a_python_caller(
    tmp_path, flags, handler, expected
):
    rows, policy = record(
        tmp_path,
        f"""import asyncio
async def job():
    try:
        raise RuntimeError("original")
    finally:
        await asyncio.sleep(0)
        try: raise KeyError("temporary")
        {handler}
async def main():
    result, = await asyncio.gather(job(), return_exceptions=True)
    assert type(result).__name__ == {expected!r}
asyncio.run(main())
""",
        flags,
    )
    assert rows["job"]["error"]["type"] == expected
    assert rows["main"]["status"] == "ok"
    assert policy["failed"] == ["error"]


@pytest.mark.parametrize("flags", MODES)
def test_nested_cleanup_in_multiple_code_objects(tmp_path, flags):
    # Each new function has its own local monitoring events. Test multiple
    # functions in one invocation and repeated runs in one interpreter.
    source = """import asyncio
async def first():
    try: raise RuntimeError("first")
    finally:
        await asyncio.sleep(0)
        try: raise KeyError("temporary")
        except KeyError: pass

async def second():
    try: raise ValueError("second")
    finally:
        try: raise OSError("temporary")
        except OSError: pass

async def main():
    results = await asyncio.gather(first(), second(), return_exceptions=True)
    assert [type(e) for e in results] == [RuntimeError, ValueError]
asyncio.run(main())
"""
    previous = sys.gettrace()
    for i in range(2):
        folder = tmp_path / str(i)
        folder.mkdir()
        rows, policy = record(folder, source, flags)
        assert sys.gettrace() is previous
        assert rows["first"]["error"]["type"] == "RuntimeError"
        assert rows["second"]["error"]["type"] == "ValueError"
        assert rows["main"]["status"] == "ok"
        assert policy["failed"] == ["error"]


@pytest.mark.parametrize("flags", MODES)
@pytest.mark.parametrize(
    ("start", "invoke"),
    [
        ("raise SystemExit(0)", "job()"),
        ("yield 1", "it = job()\nnext(it)\nit.close()"),
    ],
)
def test_handled_cleanup_error_does_not_turn_control_flow_into_failure(
    tmp_path, flags, start, invoke
):
    rows, policy = record(
        tmp_path,
        f"""def job():
    try: {start}
    finally:
        try: raise LookupError("already handled")
        except LookupError: pass
{invoke}
""",
        flags,
    )
    assert rows["job"]["status"] == "ok"
    assert "SUSPENDED" not in rows["job"].get("capture_warnings", [])
    assert not policy["failed"]


@pytest.mark.parametrize("flags", MODES)
def test_real_failure_during_normal_exit_is_not_suppressed(tmp_path, flags):
    rows, policy = record(
        tmp_path,
        """def job():
    try: raise SystemExit(0)
    finally: raise ValueError("cleanup failed")
try: job()
except ValueError: pass
""",
        flags,
    )
    assert rows["job"]["error"]["type"] == "ValueError"
    assert policy["failed"] == ["error"]


if hasattr(sys, "monitoring"):

    @pytest.mark.parametrize("flags", MODES)
    def test_nested_cleanup_does_not_enable_instruction_tracing(tmp_path, flags):
        # On CPython 3.12 enabling opcode events even briefly can slow unrelated
        # hot loops for the rest of the process. Check the cause, not wall time.
        monitor = sys.monitoring
        if any(monitor.get_tool(i) is not None for i in (3, 4)):
            pytest.skip("requires two unclaimed tool slots")
        monitor.use_tool_id(4, "other")
        try:
            rows, policy = record(
                tmp_path,
                """import sys
observed = []
def job():
    try: raise RuntimeError("original")
    finally:
        try: raise KeyError("temporary")
        except KeyError: pass
        observed.append(sys._getframe().f_trace_opcodes)
try: job()
except RuntimeError: pass
def sample(): return observed
sample()
""",
                flags,
            )
            assert rows["job"]["error"]["type"] == "RuntimeError"
            assert rows["sample"]["output"] == [False]
            assert policy["failed"] == ["error"]
            assert monitor.get_tool(4) == "other"
            assert monitor.get_tool(3) is None and monitor.get_events(3) == 0
        finally:
            monitor.free_tool_id(4)

    def test_nested_failure_when_monitor_slots_are_busy(tmp_path):
        monitor = sys.monitoring
        reserved = []
        try:
            for slot in (3, 4):
                if monitor.get_tool(slot) is None:
                    monitor.use_tool_id(slot, "other")
                    reserved.append(slot)
            rows, _ = record(
                tmp_path,
                """def job():
    try: raise RuntimeError("original")
    finally:
        try: raise KeyError("temporary")
        except KeyError: pass
try: job()
except RuntimeError: pass
""",
                (),
            )
            assert rows["job"]["error"]["type"] == "RuntimeError"
            assert all(monitor.get_tool(i) == "other" for i in reserved)
        finally:
            for i in reserved:
                monitor.free_tool_id(i)
