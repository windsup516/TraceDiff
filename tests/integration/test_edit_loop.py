"""Save a file, reload the result, and never count skipped work as measured."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

import pytest

from tracediff import TraceError, compare
from tracediff.cli import main
from tracediff.report import gate, report
from tracediff.storage.repository import Catalog

ROOT = Path(__file__).resolve().parents[2]


def run_script(entry, *args):
    folder = entry.parent / "collected"
    assert main(["run", "--dir", str(folder), *args, str(entry)]) == 0
    catalog = Catalog(folder)
    return catalog.get(catalog.rows[0]["run_id"])


def test_edit_in_a_skipped_branch_is_not_a_timing_measurement(tmp_path):
    entry = tmp_path / "main.py"
    pattern = "def fee(x):\n    if x > 7:\n        return x * {}\n    return x\nfee(3)\n"
    entry.write_text(pattern.format(5))
    before = run_script(entry, "--lines", "--io")
    entry.write_text(pattern.format(7))
    after = run_script(entry, "--lines", "--io")
    result = compare(before, after)
    (edit,) = result["code_changes"]
    assert edit["executed_after"] and edit["after_lines"] == [3]
    assert edit["hit_after"] == [] and edit["hit_before"] == []
    assert not result["summary"]["output_drifts"]
    assert gate(result, "uncovered")["failed"] == ["uncovered"]
    assert gate(result, "code")["failed"] == ["code"]
    result["gate"] = gate(result, "")
    rendered = report(result, markdown=True)
    assert "main.py:3" in rendered and "no line hit" in rendered
    assert "Self ms" in rendered and "Calls" in rendered
    assert "x *" not in rendered


def test_changed_functions_called_and_not_called(tmp_path):
    entry = tmp_path / "flow.py"
    entry.write_text("def unused(): return 12\ndef step(x): return x*3\nstep(10)\n")
    before = run_script(entry, "--lines")
    entry.write_text("def new(): return 25\ndef step(x): return x*2\nstep(10)\n")
    after = run_script(entry, "--lines")
    diff = compare(before, after)
    edits = {e["name"]: e for e in diff["code_changes"]}
    assert edits["unused"]["kind"] == "removed"
    assert edits["new"]["kind"] == "added"
    assert edits["step"]["hit_after"] == [2]
    assert edits["new"]["hit_after"] == []
    assert gate(diff, "uncovered")["failed"]
    entry.write_text(entry.read_text().replace("x*2", "x*4"))
    third = run_script(entry)
    comparison = compare(after, third)
    assert comparison["code_changes"][0]["hit_after"] is None
    assert not gate(comparison, "uncovered")["failed"]
    assert comparison["summary"]["output_drifts"] == 0


def test_correct_identity_under_nested_package_and_no_duplicate_frames(tmp_path):
    pkg = tmp_path / "pricing"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from .rates import fee\n")
    (pkg / "rates.py").write_text("def fee(x):\n    return x * 5\n")
    entry = tmp_path / "entry.py"
    entry.write_text("from pricing import fee\nprint(sum(fee(i) for i in range(30)))\n")
    try:
        data = run_script(entry, "--lines", "--io")
        step = next(n for n in data["nodes"] if n["name"] == "fee")
        assert step["node_id"] == "pricing/rates.py::fee"
        assert step["profile"]["calls"] == 30
        assert step["profile"]["io_count"] == len(step["input"]) == 8
        assert step["capture_warnings"] == ["SAMPLED_IO"]
    finally:
        for key in ("pricing", "pricing.rates"):
            sys.modules.pop(key, None)


def test_generators_and_coroutines_count_calls_not_resumptions(tmp_path):
    entry = tmp_path / "steps.py"
    entry.write_text(
        "import asyncio\n"
        "def stream():\n    for n in range(5):\n        yield n\n"
        "async def job():\n    await asyncio.sleep(0)\n    await asyncio.sleep(0)\n    return sum(stream())\n"
        "asyncio.run(job())\n"
    )
    data = run_script(entry, "--lines", "--io")
    steps = {n["name"]: n for n in data["nodes"]}
    assert steps["job"]["profile"]["calls"] == 1
    assert steps["stream"]["profile"]["calls"] == 1
    assert steps["job"]["output"] == 10
    assert steps["stream"]["output"] is None
    assert "GENERATOR_OUTPUT_OMITTED" in steps["stream"]["capture_warnings"]


def test_single_line_triple_quote_edit_identifies_changed_line(tmp_path):
    entry = tmp_path / "multiline.py"
    code = "def greeting():\n    return '''first\n{}\nlast'''\nprint(greeting())\n"
    entry.write_text(code.format("one"))
    a = run_script(entry, "--source")
    entry.write_text(code.format("two"))
    b = run_script(entry, "--source")
    (changes,) = compare(a, b)["code_changes"]
    assert changes["after_lines"] == [3]
    assert changes["after_text"] == ["two"]


def test_io_does_not_opt_into_source_capture_on_error(tmp_path):
    entry = tmp_path / "error.py"
    entry.write_text("def bad():\n    raise RuntimeError('problem')  # private_comment\nbad()\n")
    folder = tmp_path / "error-traces"
    assert main(["run", "--dir", str(folder), "--io", str(entry)]) == 1
    catalog = Catalog(folder)
    data = catalog.get(catalog.rows[0]["run_id"])
    assert "problem" in json.dumps(data)
    assert "private_comment" not in json.dumps(data)
    assert str(tmp_path) not in json.dumps(data)


def test_invalid_extension_is_not_run(tmp_path):
    entry = tmp_path / "not-python.sh"
    entry.write_text("print('hello')")
    assert main(["run", str(entry)]) == 2


@pytest.mark.parametrize(
    "key,value",
    [
        ("calls", 0),
        ("calls", True),
        ("end_line", 0),
        ("file", None),
        ("io_count", -1),
        ("intervals", [[None, 1]]),
        ("callers", {"a": "non_number"}),
        ("line_metrics", [[1, -1, 0]]),
    ],
)
def test_invalid_profile_metadata(key, value):
    store = Catalog.demo()
    run = store.get("energy-v1")
    run["nodes"][0]["profile"][key] = value
    with pytest.raises(TraceError, match="invalid profile"):
        compare(run, store.get("energy-v2"))


def test_energy_offline_demo():
    store = Catalog.demo()
    diff = compare(store.get("energy-v1"), store.get("energy-v2"))
    assert diff["summary"]["code_changes"] == 3
    assert diff["summary"]["output_drifts"] == 2
    assert "energy.py::usage_fee" in diff["diagnostics"]["same_input_drift"]
    node = next(n for n in diff["nodes"] if n["node_id"] == "energy.py::invoice")
    assert [node[k]["output"]["price_cents"] for k in ("base", "target")] == [12980, 14180]


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT delivery is POSIX-specific")
def test_real_watch_refresh_recovers_after_syntax_error(tmp_path):
    entry = tmp_path / "main.py"
    lib = tmp_path / "cost.py"
    entry.write_text("from cost import cost\nprint(cost(4))\n")
    lib.write_text("def cost(n): return n * 5\n")
    cmd = [
        sys.executable,
        "-c",
        # A background shell may pass SIG_IGN through exec. Emulate an interactive terminal.
        "import signal, runpy; signal.signal(signal.SIGINT, signal.default_int_handler); "
        "runpy.run_module('tracediff', run_name='__main__', alter_sys=True)",
        "watch",
        "--port",
        "0",
        "--no-open",
        "--lines",
        "--source",
        "--io",
        "--dir",
        str(tmp_path / "data"),
        str(entry),
    ]
    with subprocess.Popen(
        cmd, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        try:
            assert "watching" in process.stdout.readline()
            base = process.stdout.readline().strip()

            def read(path):
                with urlopen(base + "api/" + path, timeout=3) as f:
                    return json.load(f)

            def wait_for(rev):
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    state = read("health")["watch"]
                    if state["revision"] >= rev and not state["busy"]:
                        return state
                    time.sleep(0.08)
                pytest.fail("watch did not complete")

            assert wait_for(1)["exit_code"] == 0
            a = read("runs")
            assert len(a["runs"]) == 1
            entry.write_text("def bad(\n")
            assert wait_for(2)["exit_code"] == 2
            assert len(read("runs")["runs"]) == 1
            entry.write_text("from cost import cost\nprint(cost(4))\n")
            assert wait_for(3)["exit_code"] == 0
            lib.write_text("def cost(n): return n * 6\n")
            assert wait_for(4)["exit_code"] == 0
            b = read("runs")
            assert len(b["runs"]) == 3
            diff = read("diff?base=" + b["base"] + "&target=" + b["target"])
            assert diff["code_changes"][0]["file"] == "cost.py"
            assert diff["summary"]["output_drifts"] == 1
        finally:
            process.send_signal(signal.SIGINT)
            try:
                assert process.wait(timeout=10) == 0
            except subprocess.TimeoutExpired:
                process.kill()
                raise


def test_shared_callers_are_not_lost_when_leaf_is_called_first(tmp_path):
    entry = tmp_path / "sibling.py"
    entry.write_text(
        "def value(i): return i+1\n"
        "def one(): return value(3)\n"
        "def two(): return value(4)\n"
        "one()\ntwo()\n"
    )
    data = run_script(entry, "--io", "--lines")
    rows = {n["name"]: n for n in data["nodes"]}
    leaf = rows["value"]
    assert leaf["parent_id"] == rows["one"]["node_id"]
    assert leaf["depends_on"] == [rows["two"]["node_id"]]
    assert leaf["output"] == [4, 5]


def test_recursive_cycle_preserves_callers_and_one_sample_per_call(tmp_path):
    entry = tmp_path / "recursive.py"
    entry.write_text(
        "def odd(i): return False if not i else even(i-1)\n"
        "def even(i): return True if not i else odd(i-1)\n"
        "even(9)\n"
    )
    data = run_script(entry, "--io")
    rows = {n["name"]: n for n in data["nodes"]}
    assert rows["even"]["profile"]["callers"]["recursive.py::odd"] == 4
    for i in ("odd", "even"):
        p = rows[i]["profile"]
        assert len(p["call_us"]) == p["calls"] == 5
        assert p["call_us"][0] >= p["call_us"][-1]
        assert all(x >= 0 for x in p["call_us"])


def test_timings_bounded_but_keep_the_slowest_call(tmp_path):
    entry = tmp_path / "batch.py"
    entry.write_text(
        "import time\ndef step(i):\n    if i==130: time.sleep(0.005)\n"
        "for i in range(150): step(i)\n"
    )
    data = run_script(entry)
    p = next(n for n in data["nodes"] if n["name"] == "step")["profile"]
    assert p["calls"] == 150 and len(p["call_us"]) == len(p["intervals"]) == 128
    assert p["max_ms"] >= 5 and p["max_call"] == 131


def test_same_step_name_in_different_files_does_not_merge(tmp_path):
    for name in ("first_lib", "second_lib"):
        (tmp_path / (name + ".py")).write_text("def add(x): return x+1\n")
    entry = tmp_path / "multi.py"
    entry.write_text("import first_lib, second_lib\nfirst_lib.add(1)\nsecond_lib.add(2)\n")
    try:
        data = run_script(entry, "--io")
        assert {n["node_id"]: n["output"] for n in data["nodes"] if n["name"] == "add"} == {
            "first_lib.py::add": 2,
            "second_lib.py::add": 3,
        }
    finally:
        for name in ("first_lib", "second_lib"):
            sys.modules.pop(name, None)


def test_output_and_input_are_not_claimed_identical_if_only_metadata(tmp_path):
    entry = tmp_path / "meta.py"
    entry.write_text("def f(x):return x*2\nf(1)\n")
    a = run_script(entry)
    b = run_script(entry)
    report = compare(a, b)
    assert report["warnings"] == ["LIMITED_CAPTURE"]
    assert all(not n["exact_match"] and not n["io_diff"]["comparable"] for n in report["nodes"])


def test_dont_report_partial_results_when_source_changes_mid_run(tmp_path):
    entry = tmp_path / "racing.py"
    entry.write_text("from pathlib import Path\nPath(__file__).write_text('print(0)')\n")
    folder = tmp_path / "data"
    assert main(["run", "--dir", str(folder), str(entry)]) == 2
    assert not list(folder.rglob("*.jsonl"))
    assert not list(folder.rglob("*.tmp"))


def test_payment_output_drift_not_hidden_by_input_shape(tmp_path):
    entry = tmp_path / "pay.py"
    entry.write_text("def fee(x):return x*2\nfee(3)\n")
    first = run_script(entry, "--io")
    entry.write_text("def fee(x):return x*2\nfee(3)\nfee(4)\n")
    second = run_script(entry, "--io")
    result = compare(first, second)
    row = next(n for n in result["nodes"] if n["name"] == "fee")
    assert row["io_diff"]["output_ops"] == [{"op": "add", "path": "/1", "after": 8}]
    assert row["io_diff"]["input_ops"] == [{"op": "add", "path": "/1", "after": {"x": 4}}]
    assert "calls_changed" in row["reasons"]


def test_partially_covered_edits_in_one_function_are_not_silently_passed(tmp_path):
    entry = tmp_path / "partial.py"
    src = "def fee(x):\n    if x > 10:\n        return x * {}\n    return x + {}\nfee(3)\n"
    entry.write_text(src.format(5, 1))
    a = run_script(entry, "--lines", "--io")
    entry.write_text(src.format(6, 2))
    b = run_script(entry, "--lines", "--io")
    diff = compare(a, b)
    (changes,) = diff["code_changes"]
    assert changes["after_lines"] == [3, 4] and changes["hit_after"] == [4]
    diff["gate"] = gate(diff, "uncovered")
    assert diff["gate"]["failed"] == ["uncovered"]
    assert "1/2 lines hit" in report(diff, markdown=True)


def test_default_command_reports_a_bad_directory_without_a_traceback(tmp_path, monkeypatch, capsys):
    file = tmp_path / "file"
    file.write_text("not a directory")
    monkeypatch.setenv("TRACEDIFF_DIR", str(file))
    assert main([]) == 2
    assert "INVALID_DIRECTORY" in capsys.readouterr().err


def test_watch_rejects_missing_project_before_opening_a_server(tmp_path):
    assert main(["watch", "--no-open", str(tmp_path / "missing.py")]) == 2


@pytest.mark.parametrize("cmd", ["run", "exec", "watch"])
def test_recording_rejects_symlinked_root_before_launch(tmp_path, monkeypatch, capsys, cmd):
    from tracediff.profiling import watch

    def unexpected_server(**kwargs):
        pytest.fail("watch must check the destination before opening the server")

    monkeypatch.setattr(watch, "build_server", unexpected_server)
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "records"
    root.mkdir()
    (tmp_path / "alias").symlink_to(root, target_is_directory=True)
    entry = tmp_path / "work.py"
    entry.write_text("from pathlib import Path\nPath('started').touch()\n")
    args = ["--", sys.executable, str(entry)] if cmd == "exec" else [str(entry)]
    assert main([cmd, "--dir", "alias", *args]) == 2
    assert "INVALID_DIRECTORY" in capsys.readouterr().err
    assert not (tmp_path / "started").exists()
    assert not list(root.iterdir())
