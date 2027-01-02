"""Compare target-visible object release against an uninstrumented process."""

import subprocess
import sys
from pathlib import Path

import pytest

from tracediff import compare, load_run
from tracediff.cli import main
from tracediff.report import gate

ROOT = Path(__file__).resolve().parents[2]
MODES = [(), ("--lines",), *([("--hits",)] if hasattr(sys, "monitoring") else [])]
CACHED_LOCALS = sys.implementation.name == "cpython" and (3, 11) <= sys.version_info[:2] < (3, 13)


@pytest.mark.parametrize("flags", MODES)
def test_capture_preserves_release_including_closure_cells(tmp_path, flags):
    entry = tmp_path / "lifetime.py"
    entry.write_text("""events = []
class Resource:
    def __del__(self): events.append("released")

def remove(item):
    del item
    return len(events)

def replace(item):
    item = 10
    return [len(events), item]

def closed(item):
    def inner():
        nonlocal item
        del item
        return len(events)
    return inner()

def nested(item):
    def outer():
        def change(x):
            nonlocal item
            item = x
            return [len(events), x]
        return change(42)
    return outer()

def deferred(item):
    del item
    yield len(events)

for function in (remove, replace, closed, nested):
    events.clear()
    print(function(Resource()))
events.clear()
print(list(deferred(Resource())))
""")
    cmd = [sys.executable, "-S"]
    native = subprocess.check_output([*cmd, str(entry)], cwd=ROOT, timeout=15)
    profiled = subprocess.run(
        [*cmd, "-m", "tracediff", "run", "--dir", str(tmp_path), "--io", *flags, str(entry)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert profiled.returncode == 0, profiled.stderr
    assert profiled.stdout == native
    (path,) = tmp_path.rglob("*.jsonl")
    rows = {n["name"]: n for n in load_run(path)["nodes"]}
    assert rows["closed.inner"]["input"] == {}
    assert rows["replace"]["output"][1] == 10
    assert rows["nested"]["output"][1] == 42
    if CACHED_LOCALS:
        for name in ("remove", "replace", "closed", "nested", "deferred"):
            assert rows[name]["capture_gaps"]["input"] == [""]
            assert "INPUT_CAPTURE_SKIPPED" in rows[name]["capture_warnings"]
    elif sys.version_info[:2] == (3, 10):
        # 3.10's generator frame needs the narrow opcode path; ordinary
        # functions do not need a blanket input skip.
        assert rows["deferred"]["capture_gaps"]["input"] == [""]
        assert "INPUT_CAPTURE_SKIPPED" in rows["deferred"]["capture_warnings"]
        for name in ("remove", "replace", "closed", "nested"):
            assert "INPUT_CAPTURE_SKIPPED" not in rows[name].get("capture_warnings", ())


def test_strict_gate_keeps_output_verdict_and_uncertain_input_separate(tmp_path):
    path = tmp_path / "calc.py"

    def record(value):
        path.write_text(f"def change(x):\n    x += 1\n    return x\nchange({value})\n")
        label = str(value)
        assert main(["run", "--io", "--dir", str(tmp_path), "--label", label, str(path)]) == 0
        (file,) = (tmp_path / label).glob("*.jsonl")
        return load_run(file)

    left, right = record(20), record(21)
    report = compare(left, right)
    result = gate(report, "input,output,skipped")
    assert "output" in result["failed"]
    assert report["diagnostics"]["same_input_drift"] == []
    row = next(n for n in left["nodes"] if n["name"] == "change")
    assert row["output"] == 21
    if CACHED_LOCALS:
        assert row["input"] is None
        assert result["skipped"] == ["input"]
    else:
        assert row["input"] == {"x": 20}
        assert "input" in result["failed"]


def test_regular_sibling_write_does_not_block_a_verified_return(tmp_path):
    entry = tmp_path / "closure.py"
    entry.write_text(
        """events = []
class Item:
    def __del__(self): events.append(1)
def build():
    item = Item()
    def clear():
        nonlocal item
        del item
    def use(value):
        if item: clear()
        return len(events) + value
    return use
build()(5)
"""
    )

    def record(label):
        assert main(["run", "--io", "--label", label, "--dir", str(tmp_path), str(entry)]) == 0
        return load_run(next((tmp_path / label).glob("*.jsonl")))

    base, target = record("base"), record("target")
    report = compare(base, target)
    result = gate(report, "input,output,skipped")
    # Only the factory returns an unsupported callable. The non-suspending
    # reader and writer can still vouch for their own business return.
    assert result["failed"] == ["skipped"]
    assert result["skipped"] == (["input", "output"] if CACHED_LOCALS else ["output"])
    assert result["unverified_io"]["output"] == {"count": 1, "nodes": ["closure.py::build"]}
    selected = next(n for n in report["nodes"] if n["name"] == "build.use")
    assert selected["target"]["output"] == 6
    assert selected["io_diff"]["output_comparable"]
    assert all("LIFETIME_UNCERTAIN" not in n.get("capture_warnings", ()) for n in target["nodes"])


def test_skipped_credential_must_not_become_an_unmasked_return_or_error(tmp_path):
    path = tmp_path / "guard.py"
    path.write_text("""def query(token, fail):
    alias = token
    token = None
    if fail: raise RuntimeError("unexpected " + alias)
    return {"message": alias, "count": 5}
query("synthetic-marker", False)
try: query("synthetic-marker", True)
except RuntimeError: pass
def fetch(password):
    alias = password
    del password
    return {"message":alias, "price": 42}
fetch("another-marker")
""")
    assert main(["run", "--io", "--dir", str(tmp_path), str(path)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    assert "synthetic-marker" not in file.read_text()
    assert "another-marker" not in file.read_text()
    rows = {n["name"]: n for n in load_run(file)["nodes"]}
    assert rows["query"]["error"]["type"] == "RuntimeError"
    assert rows["fetch"]["output"]["price"] == 42


def test_readonly_argument_and_shadowed_inner_name_still_have_inputs(tmp_path):
    path = tmp_path / "readonly.py"
    path.write_text("""def outer(x):
    def helper(x):
        x = x + 2
        return x
    result = helper(x)
    return x, result
outer(5)
""")
    assert main(["run", "--io", "--dir", str(tmp_path), str(path)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    rows = {n["name"]: n for n in load_run(file)["nodes"]}
    assert rows["outer"]["input"] == {"x": 5}
    assert rows["outer"]["output"] == [5, 7]


def test_unseen_mapping_must_not_be_echoed_by_a_propagating_error(tmp_path):
    entry = tmp_path / "mapping.py"
    entry.write_text("""def run(data):
    error = data["token"]
    data = None
    raise ValueError("received: " + error)
def call():
    run({"token":"sample-marker"})
try: call()
except ValueError: pass
""")
    assert main(["run", "--io", "--dir", str(tmp_path), str(entry)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    assert "sample-marker" not in file.read_text()
    assert all(n["error"]["type"] == "ValueError" for n in load_run(file)["nodes"] if n["error"])


def test_repeated_calls_skip_only_input_and_never_invent_output_drift(tmp_path):
    entry = tmp_path / "multiple.py"
    entry.write_text("def pay(x):\n    x += 1\n    return x\nfor i in range(4): pay(i)\n")
    assert main(["run", "--dir", str(tmp_path), "--io", "--io-limit", "2", str(entry)]) == 0
    (path,) = tmp_path.rglob("*.jsonl")
    trace = load_run(path)
    row = next(n for n in trace["nodes"] if n["name"] == "pay")
    assert row["output"] == [1, 2]
    assert row["profile"]["calls"] == 4
    if CACHED_LOCALS:
        assert row["capture_gaps"] == {"input": ["/0", "/1"]}
    result = gate(compare(trace, trace), "output,skipped")
    assert not result["failed"] and not result["skipped"]


def test_omitted_mapping_cannot_reappear_in_a_child_or_return_value(tmp_path):
    path = tmp_path / "relay.py"
    path.write_text("""def echo(label):
    return {"note": label, "price": 42}
def relay(options):
    alias = options["nested"]["token"]
    del options
    return echo(alias)
def wrapper():
    return relay({"nested": {"token": "synthetic-marker"}})
def independent(value):
    return "seen " + value
wrapper()
independent("plain value")
""")
    assert main(["run", "--dir", str(tmp_path), "--io", str(path)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    assert "synthetic-marker" not in file.read_text()
    rows = {n["name"]: n for n in load_run(file)["nodes"]}
    assert rows["independent"]["input"] == {"value": "plain value"}
    assert rows["independent"]["output"] == "seen plain value"
    for name in ("relay", "echo", "wrapper"):
        row = rows[name]
        assert row["output"] == {"note": "[REDACTED]", "price": 42}
        assert row["capture_gaps"]["output"] == ["/note"]


def test_write_detection_never_formats_or_hashes_constants(tmp_path, capsys):
    path = tmp_path / "constants.py"
    path.write_text("""class Constant:
    def __repr__(self):
        raise AssertionError("constant formatted")
    def __hash__(self):
        raise AssertionError("constant hashed")
def keep(arg):
    return arg, 12345
code = keep.__code__
keep.__code__ = code.replace(co_consts=tuple(Constant() if c == 12345 else c for c in code.co_consts))
print(keep(72)[0])
""")
    assert main(["run", "--dir", str(tmp_path), "--io", str(path)]) == 0
    assert capsys.readouterr().out.strip() == "72"
    (file,) = tmp_path.rglob("*.jsonl")
    row = next(r for r in load_run(file)["nodes"] if r["name"] == "keep")
    assert row["input"] == {"arg": 72}


@pytest.mark.parametrize("capture", [False, True])
@pytest.mark.parametrize("flags", MODES)
def test_suspendable_release_same_line_resume_and_post_cleanup_work(tmp_path, capture, flags):
    entry = tmp_path / "resume.py"
    entry.write_text("""import sys, asyncio
events = []
class Item:
    def __del__(self): events.append(1)

def deferred(item):
    yield 0
    del item; yield len(events)
    yield sys._getframe().f_trace_opcodes

def loop(value):
    value += 1
    yield sys._getframe().f_trace_opcodes, value

async def process(item):
    await asyncio.sleep(0)
    item = 0; return len(events), sys._getframe().f_trace_opcodes

async def stream(item):
    del item; yield len(events)

async def collect():
    values = []
    async for n in stream(Item()):
        values.append(n)
    return values

print(list(deferred(Item())))
print(list(loop(42)))
events.clear()
print(asyncio.run(process(Item())))
events.clear()
print(asyncio.run(collect()))
""")
    cmd = [sys.executable, "-S"]
    native = subprocess.check_output([*cmd, str(entry)], cwd=ROOT, timeout=15)
    opts = ["--io"] if capture else []
    profiled = subprocess.run(
        [*cmd, "-m", "tracediff", "run", "--dir", str(tmp_path), *opts, *flags, str(entry)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert profiled.returncode == 0, profiled.stderr
    assert profiled.stdout == native
    (file,) = tmp_path.rglob("*.jsonl")
    rows = {r["name"]: r for r in load_run(file)["nodes"]}
    for name in ("deferred", "stream", "process", "loop"):
        assert rows[name]["profile"]["calls"] == 1
        assert rows[name]["status"] == "ok"
        assert "SUSPENDED" not in rows[name].get("capture_warnings", ())
    if capture and not CACHED_LOCALS:
        assert rows["loop"]["input"] == {"value": 42}
    if not capture:
        assert all(n["input"] is None for n in rows.values())


@pytest.mark.parametrize("flags", MODES)
def test_sibling_mutation_and_repeated_rebinding_match_native(tmp_path, flags):
    entry = tmp_path / "siblings.py"
    entry.write_text("""import sys
events = []
class Item:
    def __del__(self): events.append(1)

def factory():
    item = Item()
    def clear():
        nonlocal item
        del item
        return len(events)
    def use(scale):
        if item:
            value = clear()
        return [scale * value, len(events)]
    return use

def replace_many(item):
    del item
    for i in range(6):
        item = Item()
    yield len(events), sys._getframe().f_trace_opcodes

def caught(item):
    del item; yield len(events), sys._getframe().f_trace_opcodes

def readonly():
    item = 3
    def price(n):
        return item * n
    return price

print(factory()(3))
events.clear()
print(list(replace_many(Item())))
events.clear()
try: raise KeyError("handled in the caller")
except KeyError: print(list(caught(Item())))
print(readonly()(7))
""")
    cmd = [sys.executable, "-S"]
    native = subprocess.check_output([*cmd, str(entry)], cwd=ROOT, timeout=15)
    profiled = subprocess.run(
        [*cmd, "-m", "tracediff", "run", "--dir", str(tmp_path), "--io", *flags, str(entry)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert profiled.returncode == 0, profiled.stderr
    assert profiled.stdout == native
    (file,) = tmp_path.rglob("*.jsonl")
    rows = {r["name"]: r for r in load_run(file)["nodes"]}
    assert rows["readonly.price"]["input"] == {"n": 7}
    assert rows["factory.use"]["output"] == [3, 1]
    if CACHED_LOCALS:
        assert rows["factory.use"]["capture_gaps"] == {"input": [""]}
    assert rows["caught"]["status"] == "ok"
    if "--lines" not in flags:
        assert all(r["profile"]["line_metrics"] == [] for r in rows.values())


def test_skipped_input_string_return_cannot_be_reexposed_by_a_later_call(tmp_path):
    entry = tmp_path / "forward.py"
    entry.write_text("""def read(options):
    result = options["token"]
    del options
    return result

def forward(text):
    return text
forward(read({"token": "synthetic-marker"}))
def independent(message):
    return message
independent("valid note")
""")
    assert main(["run", "--dir", str(tmp_path), "--io", str(entry)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    assert "synthetic-marker" not in file.read_text()
    rows = {n["name"]: n for n in load_run(file)["nodes"]}
    assert rows["forward"]["capture_gaps"] == {"input": ["/text"], "output": [""]}
    assert rows["independent"]["output"] == "valid note"


def test_extended_arg_slot_is_not_confused_with_a_lower_slot(tmp_path):
    entry = tmp_path / "wide.py"
    params = ", ".join(f"p{i}=0" for i in range(261))
    entry.write_text(
        f"def change({params}):\n    del p260\n    return p0\nchange()\n"
        "def readonly(p0):\n"
        + "".join(f"    local{i} = {i}\n" for i in range(260))
        + "    return p0\nreadonly(71)\n"
    )
    assert main(["run", "--io", "--dir", str(tmp_path), str(entry)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    rows = {n["name"]: n for n in load_run(file)["nodes"]}
    assert rows["readonly"]["input"] == {"p0": 71}
    assert rows["change"]["output"] == 0
    if CACHED_LOCALS:
        assert "INPUT_CAPTURE_SKIPPED" in rows["change"]["capture_warnings"]
    else:
        assert rows["change"]["input"]["p260"] == 0


@pytest.mark.parametrize("flags", [(), ("--io",), ("--io", "--lines")])
@pytest.mark.parametrize("imported", [False, True])
def test_suspended_argument_updated_in_nested_closure_runs_once_like_native(
    tmp_path, flags, imported
):
    entry = tmp_path / "start.py"
    work = """import asyncio, sys
from pathlib import Path
marker = Path(sys.argv[1])
with marker.open("a") as f: f.write("once")
events = []
class R:
    def __del__(self): events.append(1)
def suspended(item):
    def clear():
        nonlocal item
        del item
        return len(events)
    yield 0
    yield clear()
async def queued(item):
    def stage():
        def release():
            nonlocal item
            item = None
            return len(events)
        return release()
    await asyncio.sleep(0)
    return stage()
print(list(suspended(R())))
events.clear()
print(asyncio.run(queued(R())))
print(sys.flags.no_site, sys.argv[2:])
"""
    if imported:
        (tmp_path / "worker.py").write_text(work)
        entry.write_text("import worker\n")
    else:
        entry.write_text(work)
    cmd = [sys.executable, "-S"]
    mark = tmp_path / "sentinel"
    argv = [str(entry), str(mark), "--arg", "two words"]
    native = subprocess.check_output([*cmd, *argv], cwd=ROOT, timeout=15)
    assert native.startswith(b"[0, 1]\n1\n")
    mark.unlink()
    proc = subprocess.run(
        [
            *cmd,
            "-m",
            "tracediff",
            "run",
            "--dir",
            str(tmp_path),
            "--case",
            "cart",
            "--label",
            "candidate",
            *flags,
            *argv,
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == native
    assert mark.read_text() == "once"
    (path,) = tmp_path.rglob("*.jsonl")
    trace = load_run(path)
    assert (trace["meta"]["case_id"], trace["meta"]["version"]) == ("cart", "candidate")
    if sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 10):
        assert b"LIFETIME_UNCERTAIN" in proc.stderr
        (row,) = trace["nodes"]
        assert "LIFETIME_UNCERTAIN" in row["capture_warnings"]
        assert row["process"] == {"exit_code": 0, "stdout": None}
        assert trace["meta"]["measurement"]["collector"] == "exec"
        policy = gate(compare(trace, trace), "output,uncovered,skipped")
        assert policy["failed"] == ["skipped"]
        assert policy["skipped"] == ["output", "uncovered"]
    else:
        assert b"LIFETIME_UNCERTAIN" not in proc.stderr
        assert {n["name"] for n in trace["nodes"]} >= {"suspended", "queued"}
        assert trace["meta"]["measurement"]["collector"] == "settrace"


def test_readonly_nonlocal_and_unrelated_method_stay_observable(tmp_path):
    entry = tmp_path / "price.py"
    entry.write_text("""class Prices:
    def old(self):
        rate = 0
        def update():
            nonlocal rate
            rate = 4
        update()
        return rate
    def compute(self):
        rate = 5
        def total(count):
            nonlocal rate
            return rate * count
        return total(3)
def history(item):
    def inspect():
        nonlocal item
        return item
    yield inspect()
print(Prices().compute(), list(history(1)))
""")
    assert main(["run", "--io", "--dir", str(tmp_path), str(entry)]) == 0
    (path,) = tmp_path.rglob("*.jsonl")
    rows = {row["name"]: row for row in load_run(path)["nodes"]}
    assert rows["Prices.compute.total"]["input"] == {"count": 3}
    assert rows["Prices.compute.total"]["output"] == 15
    assert rows["history"]["input"] == {"item": 1}
    assert all("LIFETIME_UNCERTAIN" not in row.get("capture_warnings", ()) for row in rows.values())


@pytest.mark.parametrize(
    "launcher", [("-Sm", "tracediff"), ("-Smtracediff",), ("-S", "-m", "tracediff")]
)
def test_native_selection_keeps_flags_script_boundary_project_root_and_exit_code(
    tmp_path, launcher
):
    import os

    package = tmp_path / "checkout"
    package.mkdir()
    (tmp_path / "tracediff_test_rates.py").write_text("base = 5\n")
    entry = package / "-calculation.py"
    entry.write_text("""import sys
from tracediff_test_rates import base
def stream(item):
    def reset():
        nonlocal item
        item = 1
    reset()
    yield item
print(sys.flags.no_site, sys.argv, base, list(stream(2)))
raise SystemExit(7)
""")
    observed = subprocess.run(
        [
            sys.executable,
            *launcher,
            "run",
            "--dir",
            str(tmp_path / "runs"),
            "--root",
            str(tmp_path),
            "--io",
            "--",
            entry.name,
            "--raw",
            "two words",
        ],
        cwd=package,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        timeout=15,
        capture_output=True,
    )
    assert observed.returncode == 7, observed.stderr
    assert observed.stdout.strip() == b"1 ['-calculation.py', '--raw', 'two words'] 5 [1]"
    (path,) = tmp_path.rglob("*.jsonl")
    trace = load_run(path)
    assert trace["meta"]["status"] == "error"
    if sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 10):
        (row,) = trace["nodes"]
        assert row["process"] == {"exit_code": 7, "stdout": None}
        assert row["error"]["type"] == "ProcessExit"
        assert "LIFETIME_UNCERTAIN" in row["capture_warnings"]
