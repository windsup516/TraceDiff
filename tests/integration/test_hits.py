"""Execution evidence must not invent per-line costs or disturb other tools."""

import sys

import pytest

from tracediff import TraceError, compare, load_run
from tracediff.cli import main
from tracediff.profiling.watch import command
from tracediff.report import gate

MONITORING = getattr(sys, "monitoring", None)


def collect(tmp_path, name, source, *flags):
    path = tmp_path / "calc.py"
    path.write_text(source)
    result = main(["run", "--io", "--label", name, "--dir", str(tmp_path), *flags, str(path)])
    assert result == 0
    return load_run(next((tmp_path / name).glob("*.jsonl")))


def test_hits_on_an_unsupported_interpreter_never_executes_workload(tmp_path, monkeypatch, capsys):
    from tracediff.profiling import hits

    # Leave coverage.py and other users of the real interpreter untouched.
    monkeypatch.setattr(hits, "sys", object())
    path = tmp_path / "entry.py"
    path.write_text("raise AssertionError('must not start')")
    assert main(["run", "--dir", str(tmp_path), "--hits", str(path)]) == 2
    assert "HITS_UNAVAILABLE" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.jsonl"))


def test_watch_forwards_hits_but_rejects_incompatible_options(tmp_path):
    from tracediff.cli import parser

    args = parser().parse_args(["watch", "--hits", "--io", "main.py", "--lines"])
    cmd = command(args, "case", tmp_path)
    assert "--hits" in cmd and cmd[-2:] == ["main.py", "--lines"]
    with pytest.raises(SystemExit):
        parser().parse_args(["watch", "--hits", "--lines", "main.py"])


if MONITORING is not None:

    def test_hits_and_lines_agree_on_changed_code_but_not_on_timing(tmp_path):
        pattern = (
            "def total(n):\n    s=0\n    for i in range(n):\n        s+=i\n"
            "    if n<0:\n        return {}\n    return s+{}\ntotal(10000)\n"
        )
        a = collect(tmp_path, "A", pattern.format(3, 1), "--hits")
        b = collect(tmp_path, "B", pattern.format(4, 2), "--hits")
        c = collect(tmp_path, "C", pattern.format(4, 2), "--lines")
        assert a["meta"]["measurement"]["collector"] == "settrace+monitoring"
        hits = next(n for n in b["nodes"] if n["name"] == "total")["profile"]
        timed = next(n for n in c["nodes"] if n["name"] == "total")["profile"]
        assert hits["line_metrics"] == []
        assert (
            hits["hit_lines"] == [2, 3, 4, 5, 7] == [line for line, _, _ in timed["line_metrics"]]
        )
        assert "hit_lines" not in timed
        d = compare(a, b)
        assert d["timing_check"]["status"] == "matched"
        assert d["code_changes"][0]["hit_after"] == [7]
        assert d["code_changes"][0]["after_lines"] == [6, 7]
        assert gate(d, "uncovered,output")["failed"] == ["output", "uncovered"]
        assert compare(b, c)["summary"]["trend"] == "incomparable"
        assert not compare(b, c)["summary"]["output_drifts"]
        d = collect(tmp_path, "default", pattern.format(4, 2))
        assert compare(d, b)["timing_check"]["differences"] == ["collector"]

    def test_monitor_is_released_after_an_error_and_never_steals_a_slot(tmp_path, capsys):
        mon = MONITORING
        before = [mon.get_tool(i) for i in range(6)]
        entry = tmp_path / "broken.py"
        entry.write_text("def fail():\n    raise ValueError('intentional')\nfail()")
        args = ["run", "--hits", "--dir", str(tmp_path), str(entry)]
        assert main(args) == 1
        assert [mon.get_tool(i) for i in range(6)] == before
        capsys.readouterr()
        occupied = []
        try:
            for slot in (3, 4):
                if mon.get_tool(slot) is None:
                    mon.use_tool_id(slot, "other")
                    occupied.append(slot)
            assert main(args) == 2
            assert "MONITORING_BUSY" in capsys.readouterr().err
            assert all(mon.get_tool(i) == "other" for i in occupied)
        finally:
            for i in occupied:
                mon.free_tool_id(i)
        assert len(list(tmp_path.rglob("*.jsonl"))) == 1
        assert [mon.get_tool(i) for i in range(6)] == before

    def test_hits_are_local_to_the_profiled_thread_and_record_both_calls(tmp_path):
        script = (
            "from threading import Thread\ndef lookup(x):\n    if x==0:\n        return 0\n"
            "    if x==1:\n        return 1\n    return 2\n"
            "lookup(0)\nt=Thread(target=lookup,args=(1,))\nt.start()\nt.join()\nlookup(2)\n"
        )
        run = collect(tmp_path, "A", script, "--hits")
        n = next(n for n in run["nodes"] if n["name"] == "lookup")
        assert n["profile"]["calls"] == 2
        assert n["output"] == [0, 2]
        assert n["profile"]["hit_lines"] == [3, 4, 5, 7]

    def test_recursive_generator_and_async_line_evidence(tmp_path):
        script = (
            "import asyncio\ndef f(n):\n    if n:\n        return f(n-1)\n    return 10\n"
            "def numbers():\n    yield 1\n    yield 2\n"
            "async def run():\n    await asyncio.sleep(0)\n    return sum(numbers())+f(2)\n"
            "asyncio.run(run())\n"
        )
        run = collect(tmp_path, "A", script, "--hits")
        rows = {n["name"]: n for n in run["nodes"]}
        assert rows["f"]["profile"]["calls"] == 3
        assert rows["f"]["profile"]["hit_lines"] == [3, 4, 5]
        assert rows["numbers"]["profile"]["hit_lines"] == [7, 8]
        assert rows["run"]["output"] == 13
        assert rows["run"]["profile"]["hit_lines"] == [10, 11]


@pytest.mark.parametrize("bad", [[0], [1, 1], [True], ["3"], [4, 2], None])
def test_invalid_hit_lines_are_rejected(tmp_path, bad):
    run = collect(tmp_path, "A", "x=1\n")
    run["nodes"][0]["profile"]["hit_lines"] = bad
    with pytest.raises(TraceError) as exc:
        compare(run, run)
    assert exc.value.code == "INVALID_PROFILE"


def test_watch_rejects_unsupported_hits_before_launch(tmp_path, monkeypatch, capsys):
    from tracediff.profiling import hits, watch

    def should_not_run(**kwargs):
        pytest.fail("watch should not launch a server")

    monkeypatch.setattr(hits, "sys", object())
    monkeypatch.setattr(watch, "build_server", should_not_run)
    entry = tmp_path / "main.py"
    entry.write_text("x=123\n")
    assert main(["watch", "--hits", str(entry)]) == 2
    assert "HITS_UNAVAILABLE" in capsys.readouterr().err


if MONITORING is not None:

    def test_single_line_functions_on_repeated_runs_with_another_slot_in_use(tmp_path):
        mon = MONITORING
        slot = 3
        before = [mon.get_tool(i) for i in range(6)]
        reserve = before[slot] is None and before[4] is None
        if reserve:
            mon.use_tool_id(slot, "other")
        try:
            for i in (1, 2, 3):
                run = collect(
                    tmp_path, f"trial-{i}", f"def add(n): return n+{i}\nadd(1)\n", "--hits"
                )
                step = next(n for n in run["nodes"] if n["name"] == "add")
                assert step["profile"]["hit_lines"] == [1] and step["output"] == 1 + i
                assert mon.get_tool(slot) == ("other" if reserve else before[slot])
        finally:
            if reserve:
                mon.free_tool_id(slot)
        assert [mon.get_tool(i) for i in range(6)] == before


def test_failed_callback_registration_releases_the_reserved_slot(monkeypatch):
    from types import SimpleNamespace

    from tracediff.profiling import hits

    released = []

    def denied(*args):
        raise RuntimeError("tool rejected")

    monitor = SimpleNamespace(
        use_tool_id=lambda i, name: None,
        free_tool_id=released.append,
        register_callback=denied,
        events=SimpleNamespace(LINE=1),
    )
    monkeypatch.setattr(hits, "sys", SimpleNamespace(monitoring=monitor))
    with pytest.raises(TraceError) as exc, hits.ExecutionMonitor() as monitor_state:
        monitor_state.line_hits()
        pytest.fail("a failed registration may not execute the script")
    assert exc.value.code == "HITS_UNAVAILABLE" and released == [3]
