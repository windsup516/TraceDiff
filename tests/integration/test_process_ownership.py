"""Exercise fork in a separate single-threaded interpreter, never in pytest itself."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tracediff import load_run

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="requires POSIX fork")


def launch(*args):
    # No site hooks (e.g. a coverage worker thread) across fork.
    return subprocess.run(
        [sys.executable, "-S", *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )


@pytest.mark.parametrize("action", ["quick", "unwind", "mismatch", "error"])
def test_child_cannot_append_publish_or_abort_inherited_sdk_run(tmp_path, action):
    script = """
import os, sys
from tracediff import trace_node, trace_run

action, root = sys.argv[1:]

@trace_node("child work")
def work(x):
    return x + 1

try:
    with trace_run("parent", directory=root, strict=True) as outer:
        with trace_node("request") as span:
            pid = os.fork()
            if pid == 0:
                assert work(4) == 5
                assert not outer.enabled
                value = [7]
                assert span.set_output(value) is value and span.output is None
                if action == "quick":
                    os._exit(0)
                if action == "mismatch":
                    with trace_node("ignored", version="other"):
                        pass
                # Starting a new child-owned trace must still work.
                with trace_run("child", directory=root, strict=True) as child:
                    assert work(5) == 6
                assert child.published
                if action == "error":
                    raise LookupError("business")
            else:
                _, status = os.waitpid(pid, 0)
                assert os.waitstatus_to_exitcode(status) == 0, status
                assert not outer.path.exists()
                span.set_output(42)
except LookupError as exc:
    assert pid == 0 and action == "error" and str(exc) == "business"
else:
    if not pid:
        assert action != "error" and not outer.published
    else:
        assert outer.published
"""
    result = launch("-c", script, action, tmp_path)
    assert result.returncode == 0, result.stderr
    assert b"TraceDiff skipped" not in result.stderr
    (parent,) = (tmp_path / "parent").glob("*.jsonl")
    (request,) = load_run(parent)["nodes"]
    assert request["node_id"] == "request" and request["output"] == 42
    if action != "quick":
        (child,) = (tmp_path / "child").glob("*.jsonl")
        (row,) = load_run(child)["nodes"]
        assert row["parent_id"] is None and row["output"] == 6
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize(
    "flags", [(), ("--lines",), *([("--hits",)] if hasattr(sys, "monitoring") else [])]
)
def test_run_child_exits_without_publishing_an_early_report(tmp_path, flags):
    entry = tmp_path / "main.py"
    entry.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def worker(): return 7\n"
        "pid = os.fork()\n"
        "if not pid:\n"
        "    raise SystemExit(worker())\n"
        "status = os.waitpid(pid, 0)[1]\n"
        "print(os.waitstatus_to_exitcode(status), len(list(Path(__file__).parent.rglob('*.jsonl'))))\n"
    )
    native = launch(entry)
    traced = launch("-m", "tracediff", "run", "--dir", tmp_path / "data", *flags, entry)
    assert native.returncode == traced.returncode == 0, traced.stderr
    assert native.stdout == traced.stdout == b"7 0\n"
    assert traced.stderr.count(b"Trace: ") == 1
    (file,) = tmp_path.rglob("*.jsonl")
    trace = load_run(file)
    assert trace["meta"]["status"] == "ok"
    assert all(n["name"] != "worker" for n in trace["nodes"])
    assert not list(tmp_path.rglob("*.tmp"))


def test_fork_in_an_open_span_does_not_touch_the_inherited_lock(tmp_path):
    # The thread that held a lock in the parent may not exist in the child.
    # Detect lock entry directly instead of forking a multithreaded interpreter.
    result = launch(
        "-c",
        """
import os, sys
from tracediff import trace_node, trace_run

class InheritedLock:
    def __enter__(self):
        raise AssertionError("acquired an inherited lock")
    def __exit__(self, *args):
        pass

with trace_run("parent", directory=sys.argv[1], strict=True) as run:
    with trace_node("parent") as span:
        pid = os.fork()
        if pid == 0:
            run.writer.lock = InheritedLock()
        else:
            _, status = os.waitpid(pid, 0)
            assert os.waitstatus_to_exitcode(status) == 0, status
            span.set_output(22)
if not pid:
    assert not run.enabled and not run.published
""",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    (path,) = tmp_path.rglob("*.jsonl")
    assert load_run(path)["nodes"][0]["output"] == 22


def test_run_does_not_snapshot_in_a_forked_worker(tmp_path):
    entry = tmp_path / "worker.py"
    entry.write_text(
        "import os, sys\n"
        "def calculate(x): return x * 2\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    print(calculate(21), sys.gettrace() is None, flush=True)\n"
        "    os._exit(0)\n"
        "assert os.waitpid(pid, 0)[1] == 0\n"
    )
    native = launch(entry)
    traced = launch("-m", "tracediff", "run", "--io", "--dir", tmp_path / "data", entry)
    assert native.returncode == traced.returncode == 0, traced.stderr
    assert native.stdout == traced.stdout == b"42 True\n"


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="line monitoring requires Python 3.12+")
@pytest.mark.parametrize("flags", [(), ("--hits",)])
def test_fork_releases_only_tracediff_monitor_and_does_not_reclaim_child_slot(tmp_path, flags):
    # When the child unwinds it must not release a new tool it did not start.
    entry = tmp_path / "slots.py"
    entry.write_text(
        "import os, sys, atexit\n"
        "mon = sys.monitoring\n"
        "mon.use_tool_id(4, 'other')\n"
        "try: raise ArithmeticError()\n"
        "except ArithmeticError:\n"
        "    try: raise ValueError()\n"
        "    except ValueError: pass\n"
        "pid = os.fork()\n"
        "if not pid:\n"
        "    print(mon.get_tool(3), mon.get_tool(4), flush=True)\n"
        "    mon.use_tool_id(3, 'worker')\n"
        "    atexit.register(lambda: print(mon.get_tool(3), flush=True))\n"
        "    raise SystemExit(0)\n"
        "print(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), mon.get_tool(3))\n"
        "mon.free_tool_id(4)\n"
    )
    result = launch("-m", "tracediff", "run", *flags, "--dir", tmp_path / "data", entry)
    assert result.returncode == 0, result.stderr
    assert result.stdout == b"None other\nworker\n0 TraceDiff\n", result.stderr
    assert len(list(tmp_path.rglob("*.jsonl"))) == 1
