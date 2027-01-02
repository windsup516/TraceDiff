"""Execute the same program with and without profiling, including import collisions."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.portable import build
from tracediff import compare, load_run
from tracediff.cli import main
from tracediff.report import gate

ROOT = Path(__file__).resolve().parents[2]


def collect(tmp_path, text, label, *, flags=("--lines",), status=0):
    entry = tmp_path / "work.py"
    entry.write_text(text, encoding="utf8")
    folder = tmp_path / label
    assert main(["run", "--io", "--dir", str(folder), *flags, str(entry)]) == status
    (file,) = folder.rglob("*.jsonl")
    return load_run(file)


@pytest.mark.parametrize("launch", ["module", "cwd", "portable"])
def test_target_can_shadow_analyzer_dependency(tmp_path, launch):
    (tmp_path / "json.py").write_text("def dumps(items): return 'custom'\n")
    entry = tmp_path / "main.py"
    entry.write_text("import json\nprint(json.dumps([1]))\n")
    out = tmp_path / "traces"
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(ROOT), os.getenv("PYTHONPATH", "")]).rstrip(os.pathsep),
    }
    opts = {"cwd": ROOT if launch == "module" else tmp_path, "env": env, "timeout": 20}
    prefix = [str(build(tmp_path))] if launch == "portable" else ["-m", "tracediff"]
    # -S deliberately gives both children a clean startup. A site .pth hook
    # such as coverage.py can preload json even in unprofiled Python.
    native = subprocess.check_output([sys.executable, "-S", str(entry)], **opts)
    result = subprocess.run(
        [sys.executable, "-S", *prefix, "run", "--io", "--dir", str(out), str(entry)],
        capture_output=True,
        **opts,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == native == b"custom\n"
    (file,) = out.rglob("*.jsonl")
    assert any(n["node_id"] == "json.py::dumps" for n in load_run(file)["nodes"])


def test_package_cache_and_main_are_scoped_even_after_failure(tmp_path, capsys):
    pkg = tmp_path / "json"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from .decoder import calc\n")
    source = pkg / "decoder.py"
    entry = "from json import calc\nprint(calc())\n"
    originals = {n: sys.modules[n] for n in ("json", "json.decoder", "__main__")}
    for n in (7, 8):
        source.write_text(f"def calc(): return {n}\n")
        os.utime(source, (1700000000, 1700000000))
        failed = n == 7
        collect(
            tmp_path, entry + ("raise ValueError()" if failed else ""), str(n), status=int(failed)
        )
        assert capsys.readouterr().out == f"{n}\n"
        assert all(sys.modules[name] is value for name, value in originals.items())
        assert json.loads('{"valid": true}')["valid"] is True


def test_no_stale_modules_or_cross_project_state(tmp_path, capsys):
    for i in (1, 2):
        project = tmp_path / str(i)
        project.mkdir()
        (project / "td_example_rules.py").write_text(f"fee = {i}\n")
        collect(project, "from td_example_rules import fee\nprint(fee)\n", "traces")
        assert capsys.readouterr().out == f"{i}\n"
        assert "td_example_rules" not in sys.modules


def test_interpreter_startup_imports_are_not_shadowed_by_project_files(tmp_path, capsys):
    for name in ("sys", "os"):
        (tmp_path / (name + ".py")).write_text("raise AssertionError('not a startup module')\n")
    collect(tmp_path, "import os, sys\nprint(os.name, sys.platform)\n", "traces")
    assert capsys.readouterr().out.strip() == f"{os.name} {sys.platform}"


def test_logical_newline_affects_the_owning_line_and_revision(tmp_path):
    before = "def f():\n    return 10 \\\n    + 5\nprint(f())\n"
    after = before.replace(" \\", "")
    a, b = collect(tmp_path, before, "a"), collect(tmp_path, after, "b")
    d = compare(a, b)
    assert a["meta"]["version"] != b["meta"]["version"]
    (edit,) = d["code_changes"]
    assert edit["node_id"] == "work.py::f" and edit["after_lines"] == edit["hit_after"] == [2]
    assert gate(d, "code,output,uncovered")["failed"] == ["code", "output"]


def test_blank_lines_comments_and_optional_newlines_are_not_edits(tmp_path):
    a = collect(tmp_path, "def f():\n    return (10\n        + 5)\nf()", "a")
    b = collect(tmp_path, "\n# note\ndef f():\n    return (10  # note\n\n        + 5)\nf()\n", "b")
    assert a["meta"]["version"] == b["meta"]["version"]
    assert not compare(a, b)["code_changes"]


def test_repeated_lines_match_earliest_base_block_first(tmp_path):
    def code(condition, delta):
        return (
            f"def f(x):\n    n=0\n    if {condition}:\n        n+=1\n    if x:\n"
            f"        n+={delta}\n    return n\nprint(f(False))\n"
        )

    a = collect(tmp_path, code("x", 2), "a")
    b = collect(tmp_path, code("not x", 1), "b")
    d = compare(a, b)
    (edit,) = d["code_changes"]
    assert edit["after_lines"] == edit["hit_after"] == [3, 4]
    assert not gate(d, "uncovered,skipped")["failed"]


@pytest.mark.parametrize("flags", [(), ("--lines",)])
@pytest.mark.parametrize("exit_stmt", ["raise SystemExit(0)", "import sys; sys.exit()"])
def test_clean_exit_after_caught_exception_is_not_a_failure(tmp_path, flags, exit_stmt):
    code = "try:\n    int('bad')\nexcept ValueError:\n    pass\n"
    a = collect(tmp_path, code, "a", flags=flags)
    b = collect(tmp_path, code + exit_stmt, "b", flags=flags)
    assert b["meta"]["status"] == "ok"
    assert b["nodes"][0]["error"] is None
    assert not gate(compare(a, b), "error")["failed"]


def test_propagating_error_and_normal_caller_remain_distinct(tmp_path):
    code = (
        "def f():\n    try:\n        int('bad')\n    except ValueError:\n"
        "        raise RuntimeError('real')\n"
        "try:\n    f()\nexcept RuntimeError:\n    pass\nraise SystemExit(0)\n"
    )
    run = collect(tmp_path, code, "b")
    nodes = {n["name"]: n for n in run["nodes"]}
    assert nodes["f"]["error"]["type"] == "RuntimeError"
    assert nodes["work.py"]["status"] == "ok"
    assert gate(compare(run, run), "error")["failed"] == ["error"]


def test_large_source_windows_preserve_local_edits_without_guessing_misses(tmp_path):
    repeated = "    x+=1\n" * 1100
    before = "def run(x):\n    x+=3\n" + repeated + "    return x\nrun(2)\n"
    a = collect(tmp_path, before, "a")
    b = collect(tmp_path, before.replace("x+=3", "x+=4"), "b")
    d = compare(a, b)
    assert d["code_changes"][0]["after_lines"] == [2]
    assert not gate(d, "uncovered,skipped")["failed"]
    c = collect(tmp_path, before.replace("x+=3", "x+=5").replace("return x", "return -x"), "c")
    wide = compare(a, c)
    assert "SOURCE_ALIGNMENT_LIMIT" in wide["warnings"]
    assert wide["code_changes"][0]["hit_after"] is None
    assert gate(wide, "code,uncovered,skipped")["failed"] == ["code", "skipped"]


def test_dynamic_imports_can_resolve_a_project_module_without_source_index(tmp_path, capsys):
    (tmp_path / "json.py").write_text("def calc(): return 42\n")
    collect(tmp_path, "import importlib\nprint(importlib.import_module('json').calc())\n", "a")
    assert capsys.readouterr().out == "42\n"
    assert sys.modules["json"] is json


def test_project_named_like_profiler_and_partial_imports(tmp_path):
    entry = tmp_path / "main.py"
    (tmp_path / "tracediff.py").write_text("def selected(): return 'project'\n")
    entry.write_text("import tracediff\nprint(tracediff.selected())\n")
    result = subprocess.run(
        [
            sys.executable,
            "-S",
            "-m",
            "tracediff",
            "run",
            "--dir",
            str(tmp_path / "traces"),
            str(entry),
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == b"project\n"


def test_compile_error_does_not_execute_or_publish(tmp_path, capsys):
    p = tmp_path / "bad.py"
    p.write_text("return 4\n")
    assert main(["run", "--dir", str(tmp_path), str(p)]) == 2
    assert "SYNTAX_ERROR" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.jsonl")) and not list(tmp_path.rglob("*.tmp"))


def test_script_globals_match_native_main(tmp_path, capsys):
    program = (
        "import __main__, builtins, sys\n"
        "print(__main__ is sys.modules['__main__'], __main__.__dict__ is globals())\n"
        "print(__builtins__ is builtins, __spec__ is None, __package__ is None)\n"
        "print(__builtins__.sum([10, 5]))\n"
    )
    collect(tmp_path, program, "script")
    assert capsys.readouterr().out == "True True\nTrue True True\n15\n"


@pytest.mark.parametrize("flag", [(), ("--lines",)])
def test_inner_exception_then_normal_return_and_reraise(tmp_path, flag):
    body = "def job():\n    try:\n        int('a')\n    except ValueError:\n        "
    normal = collect(tmp_path, body + "return None\njob()\n", "a", flags=flag)
    assert all(r["status"] == "ok" for r in normal["nodes"])
    failed = collect(tmp_path, body + "raise\njob()\n", "b", flags=flag, status=1)
    assert all(r["error"]["type"] == "ValueError" for r in failed["nodes"])


@pytest.mark.parametrize("launch", ["module", "portable"])
def test_analyzer_does_not_leave_cached_consumers_of_shadowed_modules(tmp_path, launch):
    # argparse holds a reference imported with "from gettext import gettext".
    # Removing just sys.modules["gettext"] is not enough.
    (tmp_path / "gettext.py").write_text(
        "def gettext(x): return 'local:'+x\ndef ngettext(a,b,n): return a if n==1 else b\n"
    )
    entry = tmp_path / "job.py"
    entry.write_text(
        "import argparse\nprint(argparse.ArgumentParser(prog='app',add_help=False).format_usage())\n"
    )
    prefix = ["-m", "tracediff"] if launch == "module" else [str(build(tmp_path))]
    python = [sys.executable, "-S", "-B"]
    native = subprocess.check_output([*python, str(entry)], cwd=ROOT, timeout=20)
    observed = subprocess.run(
        [*python, *prefix, "run", "--dir", str(tmp_path / "data"), str(entry)],
        capture_output=True,
        cwd=ROOT,
        timeout=20,
    )
    assert observed.returncode == 0, observed.stderr
    assert native.startswith(b"local:") and observed.stdout == native


@pytest.mark.parametrize("launch", ["module", "portable"])
def test_script_does_not_see_profiler_flags_or_pending_trace(tmp_path, launch):
    entry = tmp_path / "job.py"
    entry.write_text("import sys, os\nprint(sys.argv, sys.orig_argv, sorted(os.listdir('.')))\n")
    prefix = ["-m", "tracediff"] if launch == "module" else [str(build(tmp_path))]
    opts = {"cwd": tmp_path, "env": {**os.environ, "PYTHONPATH": str(ROOT)}, "timeout": 20}
    python = [sys.executable, "-B", "-S"]
    argv = ["job.py", "--case", "my arg"]
    for label in ("before", "after"):
        native = subprocess.check_output([*python, *argv], **opts)
        observed = subprocess.run(
            [*python, *prefix, "run", "--label", label, "--dir", "records", *argv],
            capture_output=True,
            **opts,
        )
        assert observed.returncode == 0, observed.stderr
        assert observed.stdout == native
        assert len(list((tmp_path / "records" / label).glob("*.jsonl"))) == 1


def test_old_line_join_fingerprints_are_not_evidence_of_a_change_or_equality(tmp_path):
    code = "def f():\n    return 10 \\\n    + 5\nprint(f())\n"
    separate = code.replace(" \\", "")
    # v0.3.0 produced the same tokens as two independent statements.
    legacy = collect(tmp_path, separate, "old")
    legacy["nodes"][0].pop("source_format", None)
    legacy["nodes"][1]["output"] = 15
    for label, text in (("joined", code), ("split", separate)):
        current = collect(tmp_path, text, label)
        for a, b in ((legacy, current), (current, legacy)):
            result = compare(a, b, min_delta_ms=500)
            assert "SOURCE_INDEX_MISMATCH" in result["warnings"]
            assert not result["code_changes"]
            assert not any("code_changed" in n["reasons"] for n in result["nodes"])
            assert not any(n["exact_match"] for n in result["nodes"])
            assert gate(result, "code,uncovered,skipped")["skipped"] == ["code", "uncovered"]
            assert result["summary"]["output_drifts"] == (label == "split")


@pytest.mark.parametrize("mode", ["-I"] + (["-P"] if hasattr(sys.flags, "safe_path") else []))
def test_isolated_interpreter_does_not_gain_a_new_import_path(tmp_path, mode):
    # Neither the entry directory nor the zipapp belongs on the safe import path.
    (tmp_path / "json.py").write_text("def dumps(items): return 'local'\n")
    entry = tmp_path / "main.py"
    entry.write_text("import sys, json\nprint(json.dumps([1]))\nprint(sys.path)\n")
    python = [sys.executable, mode, "-S"]
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    native = subprocess.check_output([*python, str(entry)], cwd=tmp_path, env=env, timeout=20)
    result = subprocess.run(
        [*python, str(build(tmp_path)), "run", "--io", "--dir", "logs", str(entry)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == native and native.splitlines()[0] == b"[1]"
    (trace,) = (tmp_path / "logs").rglob("*.jsonl")
    manifest = load_run(trace)["nodes"][0]["source_index"]
    assert {s["file"] for s in manifest} == {"main.py"}


def test_watch_child_keeps_interpreter_import_flags(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tracediff.cli import parser
    from tracediff.profiling.watch import command

    args = parser().parse_args(["watch", "main.py"])
    monkeypatch.setattr(sys, "argv", ["tool.pyz", "watch", "main.py"])
    monkeypatch.setattr(sys, "flags", SimpleNamespace(isolated=True, safe_path=True, no_site=True))
    child = command(args, "case", tmp_path)
    assert child[:3] == [sys.executable, "-I", "-S"]
    assert child[3].endswith("tool.pyz")


@pytest.mark.parametrize(
    "flags", [[], ["-E"]] + ([["-P"]] if hasattr(sys.flags, "safe_path") else [])
)
def test_pythonpath_src_layout_respects_the_interpreters_actual_search_order(tmp_path, flags):
    src = tmp_path / "src"
    src.mkdir()
    (src / "json.py").write_text("def dumps(items): return 'from-src'\n")
    job = tmp_path / "job.py"
    job.write_text("import json\nprint(json.dumps([1]))\n")
    opts = {
        "cwd": tmp_path,
        "env": {**os.environ, "PYTHONPATH": os.pathsep.join(["missing-dir", "src"])},
        "timeout": 20,
    }
    exe = [sys.executable, "-S", *flags]
    native = subprocess.check_output([*exe, "job.py"], **opts)
    actual = subprocess.run(
        [*exe, str(build(tmp_path)), "run", "--io", "--dir", "traces", "job.py"],
        capture_output=True,
        **opts,
    )
    assert actual.returncode == 0, actual.stderr
    assert actual.stdout == native == (b"[1]\n" if "-E" in flags else b"from-src\n")
    (trace,) = (tmp_path / "traces").rglob("*.jsonl")
    nodes = load_run(trace)["nodes"]
    assert ("src/json.py::dumps" in {n["node_id"] for n in nodes}) == ("-E" not in flags)


def test_native_adapter_preserves_startup_for_introspective_python(tmp_path):
    source = tmp_path / "state.py"
    source.write_text(
        "import sys\nprint('argparse' in sys.modules, 'json' in sys.modules, sys.gettrace())\n"
    )
    native = [sys.executable, "-B", "-S", source.name]
    expected = subprocess.check_output(native, cwd=tmp_path, timeout=10)
    observed = subprocess.run(
        [sys.executable, str(build(tmp_path)), "exec", "--stdout", "text", "--", *native],
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
    )
    assert observed.returncode == 0, observed.stderr
    assert observed.stdout == expected == b"False False None\n"


def test_snapshot_cannot_consume_lazy_values_or_change_program_result(tmp_path):
    entry = tmp_path / "lazy.py"
    entry.write_text(
        "class Queue(list):\n"
        "    def __iter__(self):\n"
        "        while self:\n"
        "            yield self.pop(0)\n"
        "def count(queue):\n"
        "    return len(queue)\n"
        "queue = Queue([1, 2, 3])\n"
        "print(count(queue), sum(queue))\n"
    )
    out = tmp_path / "data"
    native = subprocess.check_output([sys.executable, "-S", str(entry)], cwd=ROOT, timeout=10)
    result = subprocess.run(
        [sys.executable, "-S", "-m", "tracediff", "run", "--io", "--dir", str(out), str(entry)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == native == b"3 6\n"
    (file,) = out.rglob("*.jsonl")
    row = next(n for n in load_run(file)["nodes"] if n["name"] == "count")
    assert row["capture_gaps"] == {"input": ["/queue"]} and row["output"] == 3


@pytest.mark.parametrize("caught", [False, True])
def test_profiler_error_does_not_republish_masked_arguments(tmp_path, caught):
    source = (
        "def work(api_key):\n"
        "    raise LookupError('rejected: ' + api_key)\n"
        "def outer():\n"
        "    work('synthetic-echo-marker')\n"
    )
    source += "try: outer()\nexcept LookupError: pass\n" if caught else "outer()\n"
    trace = collect(tmp_path, source, "A", status=int(not caught))
    rows = {r["name"]: r for r in trace["nodes"]}
    assert rows["work"]["input"]["api_key"] == "[REDACTED]"
    assert rows["outer"]["error"]["type"] == "LookupError"
    assert "synthetic-echo-marker" not in json.dumps(trace)


def test_profiler_ordinary_error_keeps_usable_diagnostic(tmp_path):
    trace = collect(tmp_path, "def work(): raise LookupError('missing-row')\nwork()", "A", status=1)
    assert all("missing-row" in row["error"]["message"] for row in trace["nodes"])


@pytest.mark.parametrize("launcher", [("-OSm", "tracediff"), ("-OSmtracediff",)])
def test_dash_script_keeps_native_argv_and_interpreter_mode(tmp_path, launcher):
    job = tmp_path / "-bill.py"
    job.write_text("import sys\nprint(__debug__, sys.argv, sys.orig_argv)\n")
    args = ["--", job.name, "-m", "tracediff", "two words"]
    opts = {"cwd": tmp_path, "env": {**os.environ, "PYTHONPATH": str(ROOT)}, "timeout": 15}
    native = subprocess.check_output([sys.executable, "-OS", *args], **opts)
    proc = subprocess.run(
        [sys.executable, *launcher, "run", "--dir", "reports", *args],
        capture_output=True,
        **opts,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == native


def test_watch_relaunch_preserves_optimization_and_dash_script(tmp_path, monkeypatch):
    from tracediff.cli import parser
    from tracediff.profiling.watch import command

    job = tmp_path / "-bill.py"
    job.write_text("import sys\nprint(__debug__, sys.argv)\n")
    tool = str(build(tmp_path))
    raw = ["watch", "--label=-candidate", "--", job.name, "--case", "inner"]
    monkeypatch.setattr(sys, "argv", [tool, *raw])
    monkeypatch.setattr(sys, "orig_argv", [sys.executable, "-OS", tool, *raw])
    launch = command(parser().parse_args(raw), "-bill.py@sample", tmp_path / "data")
    assert launch[1:2] == ["-OS"]
    assert launch[-4:] == ["--", job.name, "--case", "inner"]
    result = subprocess.run(launch, cwd=tmp_path, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == b"False ['-bill.py', '--case', 'inner']"
    (path,) = tmp_path.rglob("*.jsonl")
    meta = load_run(path)["meta"]
    assert (meta["version"], meta["case_id"]) == ("-candidate", "-bill.py@sample")


@pytest.mark.parametrize("cmd", ["run", "watch"])
@pytest.mark.parametrize("tail", [["--"], ["--", "a b", "-v"], ["--", "--", "--case", "X"]])
def test_script_separator_is_not_an_analyzer_option(cmd, tail):
    from tracediff.cli import parser

    for prefix in [[], ["--"]]:
        opts = parser().parse_args([cmd, "--case", "main.py", *prefix, "main.py", *tail])
        assert opts.script == "main.py" and opts.arguments == tail
        assert opts.case == "main.py"


@pytest.mark.parametrize("cmd", ["run", "watch"])
def test_script_is_still_required(cmd):
    from tracediff.cli import parser

    for rest in ([], ["--"]):
        with pytest.raises(SystemExit) as failure:
            parser().parse_args([cmd, "--io", *rest])
        assert failure.value.code == 2


@pytest.mark.parametrize("cmd", ["run", "watch"])
def test_script_options_are_never_trace_flag_abbreviations(cmd):
    from tracediff.cli import parser

    tail = ["--i", "--h", "--hits", "--help", "--", "a b"]
    args = parser().parse_args([cmd, "job.py", *tail])
    assert args.arguments == tail
    assert not args.io and not args.hits


@pytest.mark.parametrize("mode", ["-E", "-I"])
def test_suspended_closure_does_not_enable_ignored_import_paths(tmp_path, mode):
    src = tmp_path / "src"
    src.mkdir()
    (src / "td_ignored.py").write_text("value = 'not expected'\n")
    entry = tmp_path / "run.py"
    entry.write_text("""import sys
def batch(item):
    def release():
        nonlocal item
        del item
    yield release()
try:
    import td_ignored
except ImportError:
    print(sys.flags.ignore_environment, sys.flags.isolated, list(batch(1)))
else:
    print('wrong path')
""")
    opts = {"cwd": tmp_path, "env": {**os.environ, "PYTHONPATH": str(src)}, "timeout": 15}
    python = [sys.executable, mode, "-S"]
    native = subprocess.check_output([*python, entry.name], **opts)
    result = subprocess.run(
        [*python, str(build(tmp_path)), "run", "--io", "--dir", "data", entry.name],
        capture_output=True,
        **opts,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == native and b"wrong path" not in native
    (trace,) = tmp_path.rglob("*.jsonl")
    assert load_run(trace)["meta"]["status"] == "ok"
