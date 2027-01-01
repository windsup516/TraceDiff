import asyncio
import os
import warnings
from pathlib import Path

import pytest

from tracediff import trace_node, trace_run
from tracediff.engine import TraceError
from tracediff.storage import load_run


def test_implicit_capture_and_signature(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACEDIFF_DIR", str(tmp_path))

    @trace_node(name="greet", version="v1")
    def greet(who, loud=False):
        return who.upper() if loud else who

    assert greet("Alice") == "Alice" and greet.__name__ == "greet"
    (path,) = tmp_path.glob("v1/*.jsonl")
    (row,) = load_run(path)["nodes"]
    assert row["input"] == {"who": "Alice", "loud": False}
    assert row["output"] == "Alice" and row["latency_ms"] >= 0
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


def test_context_dag_and_atomic_commit(tmp_path):
    with trace_run("v2", case_id="orders", directory=tmp_path, strict=True) as run:
        with trace_node("root") as root:
            root.set_input({"qty": 2})
            with trace_node("child", node_id="sub") as child:
                child.set_output(["child"])
            root.set_output({"ok": True})
        with trace_node("join", parent_id="root", depends_on=["sub"], tags={"price": 2}) as span:
            span.set_output(2)
        assert not run.path.exists()
    result = load_run(run.path)
    sub, root, join = result["nodes"]
    assert sub["parent_id"] == "root" and root["parent_id"] is None
    assert join["depends_on"] == ["sub"] and join["tags"] == {"price": 2}
    assert result["meta"]["duration_ms"] >= root["latency_ms"]
    assert not list(tmp_path.rglob("*.tmp"))


def test_relative_trace_directory_survives_workload_chdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "work").mkdir()
    with trace_run("v1", directory="records", strict=True) as run:
        with trace_node("action") as span:
            span.set_input(1)
            monkeypatch.chdir(tmp_path / "work")
            span.set_output(2)
    assert run.published and run.path.is_file()
    assert run.path.parent.parent == (tmp_path / "records").resolve()
    assert load_run(run.path)["nodes"][0]["output"] == 2
    assert not list(tmp_path.rglob("*.tmp"))


def test_business_error_after_chdir_is_recorded_and_reraised(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRACEDIFF_DIR", raising=False)
    (tmp_path / "work").mkdir()
    with pytest.raises(ArithmeticError, match="calculation failed"):
        with trace_run("v1", strict=True) as run, trace_node("calculate"):
            monkeypatch.chdir(tmp_path / "work")
            raise ArithmeticError("calculation failed")
    assert run.path.parent.parent == (tmp_path / ".tracediff" / "traces").resolve()
    trace = load_run(run.path)
    assert trace["meta"]["status"] == trace["nodes"][0]["status"] == "error"
    assert not list(tmp_path.rglob("*.tmp"))


def test_invalid_run_after_chdir_cleans_up_original_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "work").mkdir()
    with pytest.raises(TraceError) as exc:
        with trace_run("v1", directory="records", strict=True):
            with trace_node("child", parent_id="missing"):
                monkeypatch.chdir(tmp_path / "work")
    assert exc.value.code == "MISSING_PARENT"
    assert not list(tmp_path.rglob("*.jsonl"))
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize("mode", ["disabled", "best_effort", "strict"])
def test_missing_working_directory_obeys_capture_policy(tmp_path, monkeypatch, mode):
    @trace_node("calculate")
    def calculate():
        return 42

    def unavailable(path):
        raise FileNotFoundError("temporary working directory removed")

    monkeypatch.chdir(tmp_path)
    with monkeypatch.context() as m, warnings.catch_warnings(record=True) as caught:
        # Simulate a removed working directory without breaking pytest's own cwd.
        m.setattr(Path, "absolute", unavailable)
        warnings.simplefilter("always")
        if mode == "strict":
            with pytest.raises(FileNotFoundError), trace_run("v1", strict=True):
                pytest.fail("the workload must not start")
        else:
            with trace_run("v1", enabled=mode != "disabled") as run:
                assert calculate() == 42
            assert not run.published
    assert len(caught) == (1 if mode == "best_effort" else 0)
    if caught:
        assert str(caught[0].message) == "TraceDiff skipped this run (FileNotFoundError)"
    assert not list(tmp_path.iterdir())


def test_symlinked_trace_directory_is_still_rejected(tmp_path):
    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(TraceError, match="invalid directory"):
        with trace_run("v1", directory=link, strict=True):
            pass


def test_mutable_input_is_frozen_before_call(tmp_path):
    @trace_node("change")
    def change(x):
        x.append(2)
        return x

    with trace_run("v", directory=tmp_path) as run:
        change([1])
    (n,) = load_run(run.path)["nodes"]
    assert n["input"] == {"x": [1]} and n["output"] == [1, 2]


def test_failure_preserves_traceback_and_redacts(tmp_path):
    raw = "fixture-secret-val"

    @trace_node("check")
    def check(api_key):
        raise LookupError("rejected " + api_key)

    with pytest.raises(LookupError, match="rejected"):
        with trace_run("v", directory=tmp_path) as run:
            check(raw)
    data = load_run(run.path)
    assert raw not in run.path.read_text()
    assert data["meta"]["status"] == "error"
    (n,) = data["nodes"]
    assert n["output"] is None and n["status"] == "error"
    assert n["error"]["type"] == "LookupError" and "in check" in n["error"]["stack"]


def test_handled_error_marks_node_not_run(tmp_path):
    with trace_run("v", directory=tmp_path) as run:
        with pytest.raises(RuntimeError), trace_node("failed"):
            raise RuntimeError("retry")
    data = load_run(run.path)
    assert data["nodes"][0]["status"] == "error" and data["meta"]["status"] == "ok"


def test_async_isolation(tmp_path):
    @trace_node("leaf")
    async def leaf(i):
        await asyncio.sleep(0)
        return i

    async def job(i):
        with trace_run("v", case_id=str(i), directory=tmp_path, strict=True) as run:
            with trace_node("req" + str(i)):
                assert await leaf(i) == i
        return load_run(run.path)

    async def all_jobs():
        return await asyncio.gather(*(job(i) for i in range(12)))

    traces = asyncio.run(all_jobs())
    assert len({t["meta"]["run_id"] for t in traces}) == 12
    for i, t in enumerate(traces):
        n = t["nodes"][0]
        assert n["parent_id"] == "req" + str(i)
        assert n["output"] == i


def test_disabled_no_files(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACEDIFF_DISABLED", "1")
    with trace_run("v", directory=tmp_path), trace_node("x") as t:
        t.set_output(42)
    assert not list(tmp_path.iterdir())


def test_duplicate_explicit_strict_mode(tmp_path):
    with pytest.raises(TraceError) as error:
        with trace_run("v", directory=tmp_path, strict=True):
            for _ in range(2):
                with trace_node("x"):
                    pass
    assert error.value.code == "DUPLICATE_NODE_ID"
    assert not list(tmp_path.rglob("*.jsonl"))


def test_business_wins_on_storage_failure(tmp_path):
    path = tmp_path / "not_a_directory"
    path.write_text("original")

    @trace_node("f")
    def work():
        return 42

    with pytest.warns(RuntimeWarning), trace_run("v", directory=path):
        assert work() == 42
    assert path.read_text() == "original"


def test_storage_failure_never_swallows_real_exception(tmp_path):
    with pytest.raises(KeyError), pytest.warns(RuntimeWarning):
        with trace_run("v", directory=tmp_path, strict=True):
            with trace_node("x", parent_id="missing"):
                raise KeyError("business")


def test_cyclic_large_and_unsupported_objects(tmp_path):
    class BadRepr:
        def __repr__(self):
            raise RuntimeError("never call")

    x = []
    x.append(x)
    with trace_run("v", directory=tmp_path, max_chars=128) as run:
        with trace_node("node") as span:
            span.set_input([x, BadRepr()])
            span.set_output("a" * 20000)
    (n,) = load_run(run.path)["nodes"]
    assert n["capture_warnings"] and len(n["output"]) < 200
    assert "never call" not in run.path.read_text()


def test_redaction_and_metadata(tmp_path):
    value = "sensitive-text-not-to-be-logged"
    with trace_run("v", directory=tmp_path, redact_keys=["email"]) as run:
        with trace_node("x", tags={"cookie": value}) as span:
            span.set_input({"nested": {"Authorization": value, "email": value}})
            span.set_output({"data": value, "access_token": value})
    assert value not in run.path.read_text()
    with trace_run("v", directory=tmp_path, capture="metadata") as run:
        with pytest.raises(RuntimeError), trace_node("x", tags={"plain": value}) as span:
            span.set_input(value)
            raise RuntimeError(value)
    assert value not in run.path.read_text()
    (n,) = load_run(run.path)["nodes"]
    assert n["input"] is None and n["capture_warnings"]


def test_version_not_a_directory_escape(tmp_path):
    with trace_run("release/../hotfix", directory=tmp_path, strict=True) as run:
        with trace_node("x"):
            pass
    assert run.path.resolve().parent.parent == tmp_path
    assert load_run(run.path)["meta"]["version"] == "release/../hotfix"
