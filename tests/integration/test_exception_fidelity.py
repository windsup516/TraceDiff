"""A recorder is not an extra user of an exception's formatting or attribute hooks."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tracediff import load_run
from tracediff.cli import main
from tracediff.profiling.runner import Profiler

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("caught", [True, False])
@pytest.mark.parametrize("capture", [True, False])
def test_exception_hooks_match_native_execution(tmp_path, caught, capture):
    entry = tmp_path / "work.py"
    entry.write_text(
        """class Failure(Exception):
    @property
    def __class__(self):
        print("class queried", flush=True)
        raise RuntimeError("class queried")

    def __str__(self):
        print("converted", flush=True)
        return "displayed to the user"

def work():
    raise Failure("raw argument")
"""
        + ("try: work()\nexcept Failure: print('caught')\n" if caught else "work()\n")
    )
    prefix = [sys.executable, "-S"]
    flags = ["--io"] if capture else []
    native = subprocess.run([*prefix, str(entry)], cwd=ROOT, capture_output=True, timeout=15)
    traced = subprocess.run(
        [*prefix, "-m", "tracediff", "run", "--dir", str(tmp_path), *flags, str(entry)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert native.returncode == traced.returncode == int(not caught), traced.stderr
    assert native.stdout == traced.stdout
    if not caught:
        assert b"Failure: displayed to the user" in native.stderr
        assert b"Failure: displayed to the user" in traced.stderr
    (file,) = tmp_path.rglob("*.jsonl")
    rows = {r["name"]: r for r in load_run(file)["nodes"]}
    assert rows["work"]["error"]["type"] == "Failure"
    assert rows["work.py"]["status"] == ("ok" if caught else "error")
    assert "raw argument" not in file.read_text()


def test_nested_exception_arguments_never_trigger_formatting(tmp_path, capsys):
    entry = tmp_path / "work.py"
    entry.write_text("""events = []
class Argument:
    def __str__(self):
        events.append("str")
        return "private"
    def __repr__(self):
        events.append("repr")
        return "private"
def work(error): raise error
for exc in (ValueError(Argument()), KeyError(Argument()), OSError(2, 'bad', Argument())):
    try: work(exc)
    except Exception: pass
print(events)
""")
    assert main(["run", "--io", "--dir", str(tmp_path), str(entry)]) == 0
    assert capsys.readouterr().out == "[]\n"
    (file,) = tmp_path.rglob("*.jsonl")
    assert "private" not in file.read_text()


@pytest.mark.parametrize("count", [128, 129])
def test_bounded_error_filter_never_forgets_a_sampled_value(tmp_path, count):
    entry = tmp_path / "work.py"
    entry.write_text(
        """def worker(data):
    raise ValueError("received:" + data[-1]["token"])
try:
    worker([{"token": "sample-%04d" % i} for i in range("""
        + str(count)
        + """)])
except ValueError: pass
"""
    )
    assert main(["run", "--io", "--dir", str(tmp_path), str(entry)]) == 0
    (file,) = tmp_path.rglob("*.jsonl")
    assert "sample-" not in file.read_text()
    row = next(n for n in load_run(file)["nodes"] if n["name"] == "worker")
    assert row["error"]["type"] == "ValueError"
    assert row["error"]["message"] == ("received:[REDACTED]" if count == 128 else "[omitted]")


def test_dynamic_filenames_are_not_retained_in_the_profiler():
    import weakref

    class Filename(str):
        pass

    index = SimpleNamespace(lookup={("script.py", "<module>", 1): "root"})
    observer = Profiler(index, with_io=False, lines=False)
    assert observer._key(compile("x = 1", "script.py", "exec")) == "root"
    names = [Filename(f"<dynamic-{i}>") for i in range(100)]
    refs = [weakref.ref(name) for name in names]
    for name in names:
        assert (
            observer._key(SimpleNamespace(co_filename=name, co_name="run", co_firstlineno=1))
            is None
        )
    del name, names
    assert not any(ref() is not None for ref in refs)


@pytest.mark.parametrize("with_io", [True, False])
def test_profiler_does_not_delay_disposal_of_handled_exception_arguments(tmp_path, with_io):
    source = tmp_path / "finalize.py"
    source.write_text(
        """events = []
class Resource:
    def __del__(self):
        events.append("released")
def work():
    try: raise ValueError(Resource())
    except ValueError: pass
    print(events)
work()
"""
    )
    flags = ["--io"] if with_io else []
    native = subprocess.check_output([sys.executable, "-S", str(source)], cwd=ROOT, timeout=10)
    run = subprocess.run(
        [
            sys.executable,
            "-S",
            "-m",
            "tracediff",
            "run",
            "--dir",
            str(tmp_path),
            *flags,
            str(source),
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=10,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout == native
    (file,) = tmp_path.rglob("*.jsonl")
    assert all(n["status"] == "ok" for n in load_run(file)["nodes"])


@pytest.mark.parametrize("broken", [False, True])
def test_custom_excepthook_runs_once_and_cannot_erase_original_failure(tmp_path, broken, capsys):
    source = tmp_path / "custom.py"
    source.write_text(
        "import sys\n"
        "def report(cls, value, tb):\n"
        "    print(cls.__name__, str(value), tb.tb_frame.f_code.co_name)\n"
        + ("    raise RuntimeError('hook failed')\n" if broken else "")
        + "sys.excepthook = report\nraise LookupError('original')\n"
    )
    old = sys.excepthook
    try:
        assert main(["run", "--io", "--dir", str(tmp_path), str(source)]) == 1
        assert sys.excepthook is old
    finally:
        sys.excepthook = old
    output = capsys.readouterr()
    assert output.out == "LookupError original <module>\n"
    if broken:
        assert "hook failed" in output.err and "LookupError: original" in output.err
    (file,) = tmp_path.rglob("*.jsonl")
    trace = load_run(file)
    assert trace["meta"]["status"] == "error"
    assert trace["nodes"][0]["error"]["type"] == "LookupError"


def test_non_utf8_mapping_key_cannot_abort_a_valid_script(tmp_path, capsys):
    entry = tmp_path / "app.py"
    entry.write_text(
        "def run(data): return len(data)\nprint(run({chr(0xdfff): 5, '?': 7, 'ok': True}))\n"
    )
    assert main(["run", "--io", "--dir", str(tmp_path), str(entry)]) == 0
    assert capsys.readouterr().out == "3\n"
    (file,) = tmp_path.rglob("*.jsonl")
    row = next(r for r in load_run(file)["nodes"] if r["name"] == "run")
    assert row["input"] == {"data": {"?": 7, "ok": True}}
    assert row["capture_gaps"] == {"input": ["/data"]}
    assert row["output"] == 3
