"""A black-box command is a process, not an automatically traced call graph."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tracediff import TraceError, compare, load_run
from tracediff.cli import main
from tracediff.report import gate

ROOT = Path(__file__).resolve().parents[2]


def invoke(path, label, code, *flags, args=(), stdin=b"", expected=0):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tracediff",
            "exec",
            "--dir",
            str(path / "data"),
            "--label",
            label,
            *flags,
            "--",
            sys.executable,
            "-c",
            code,
            *args,
        ],
        input=stdin,
        cwd=path,
        timeout=20,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    assert result.returncode == expected, result.stderr
    assert not list(path.rglob("*.tmp"))
    (file,) = (path / "data" / label).glob("*.jsonl")
    return load_run(file), result


def test_no_shell_no_payload_and_native_stdio(tmp_path):
    (tmp_path / "cwd.txt").write_text("here")
    arg = "private marker; echo oops $(echo x) *.txt --help"
    code = (
        "import sys\nprint(open('cwd.txt').read(), sys.argv[1], input())\n"
        "print('stderr-only', file=sys.stderr)"
    )
    a, p = invoke(tmp_path, "A", code, args=(arg,), stdin=b"my-input\n")
    assert p.stdout.decode().strip() == "here " + arg + " my-input"
    assert b"stderr-only" in p.stderr
    assert a["meta"]["measurement"]["collector"] == "exec"
    (node,) = a["nodes"]
    assert "profile" not in node and node["node_id"] == "process"
    assert node["latency_ms"] == a["meta"]["duration_ms"] > 0
    assert node["input"] is node["output"] is None
    assert node["process"] == {"exit_code": 0, "stdout": None}
    for private in [str(tmp_path), "my-input", "private marker", "stderr-only", "cwd.txt"]:
        assert private not in json.dumps(a)
    b, p = invoke(tmp_path, "B", code, args=(arg,), stdin=b"updated\n")
    assert b"Compared with A" in p.stderr
    assert a["meta"]["case_id"] == b["meta"]["case_id"]
    d = compare(a, b)
    assert d["timing_check"]["status"] == "unverified"
    assert gate(d, "input,output,code,uncovered,skipped")["skipped"] == [
        "code",
        "input",
        "output",
        "uncovered",
    ]


def test_process_failure_preserves_code_without_capturing_error_payload(tmp_path):
    a, p = invoke(
        tmp_path, "bad", "print('private'); raise SystemExit(7)", "--stdout", "text", expected=7
    )
    assert p.stdout == b"private\n"
    assert a["meta"]["status"] == "error" and a["nodes"][0]["process"]["exit_code"] == 7
    assert a["nodes"][0]["output"] is None and "private" not in json.dumps(a)
    assert gate(compare(a, a), "error")["failed"] == ["error"]


def test_json_output_diff_reports_exact_field_without_claiming_a_shared_input(tmp_path, capsys):
    def capture(label, fee):
        return invoke(
            tmp_path,
            label,
            f"print('{{\"fee_cents\":{fee}}}')",
            "--case",
            "limit",
            "--stdout",
            "json",
        )

    a, _ = capture("A", 0)
    b, p = capture("B", 600)
    assert b"output changed" in p.stderr and p.stdout == b'{"fee_cents":600}\n'
    d = compare(a, b)
    assert d["diagnostics"]["same_input_drift"] == []
    assert gate(d, "input,output")["skipped"] == ["input"]
    assert gate(d, "output,skipped")["failed"] == ["output"]
    assert d["nodes"][0]["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/fee_cents", "before": 0, "after": 600}
    ]
    assert main(["suite", "A", "B", "--dir", str(tmp_path / "data"), "--format", "json"]) == 1
    assert json.loads(capsys.readouterr().out)["cases"][0]["failed"] == ["output"]


def test_text_tee_keeps_exact_bytes_and_skips_unlike_formats(tmp_path):
    code = "import sys; sys.stdout.buffer.write(b'123\\r\\n')"
    a, p = invoke(tmp_path, "A", code, "--stdout", "text")
    b, q = invoke(tmp_path, "B", code, "--stdout", "json")
    assert p.stdout == q.stdout == b"123\r\n"
    assert a["nodes"][0]["output"] == "123\r\n" and b["nodes"][0]["output"] == 123
    d = compare(a, b)
    assert d["timing_check"]["status"] == "incomparable"
    assert not d["summary"]["output_drifts"]
    assert gate(d, "output,skipped")["skipped"] == ["output"]


@pytest.mark.parametrize(
    "data,mode",
    [
        (b"\xffbinary", "text"),
        (b'{"x":1,"x":2}', "json"),
        (b"{}{}", "json"),
        (b"not-json", "json"),
        (b"NaN", "json"),
        (b"x" * 131072, "text"),
    ],
)
def test_unusable_output_is_forwarded_but_never_claimed_equal(tmp_path, data, mode):
    code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    run, p = invoke(tmp_path, "v", code, "--stdout", mode, stdin=data)
    assert p.stdout == data and run["nodes"][0]["output"] is None
    assert run["nodes"][0]["capture_gaps"]["output"] == [""]
    assert gate(compare(run, run), "output,skipped")["failed"] == ["skipped"]


def test_json_null_and_redacted_fields_are_distinct_from_an_absent_result(tmp_path):
    a, _ = invoke(tmp_path, "a", "print('null')", "--stdout", "json")
    assert not gate(compare(a, a), "output,skipped")["failed"]
    b, _ = invoke(
        tmp_path, "b", """print('{"token":"not-for-records","answer":4}')""", "--stdout", "json"
    )
    assert "not-for-records" not in json.dumps(b)
    assert b["nodes"][0]["capture_gaps"] == {"output": ["/token"]}


def test_default_labels_keep_the_last_pair_and_invalid_commands_publish_nothing(tmp_path, capsys):
    args = ["exec", "--dir", str(tmp_path), "--", sys.executable, "-c", "pass"]
    assert main(args) == main(args) == 0
    versions = {load_run(p)["meta"]["version"] for p in tmp_path.rglob("*.jsonl")}
    assert len(versions) == 2 and all(v.startswith("run-") for v in versions)
    assert main(["exec", "--dir", str(tmp_path), "--"]) == 2
    assert main(["exec", "--dir", str(tmp_path), "--", str(tmp_path / "not-a-command")]) == 2
    assert len(list(tmp_path.rglob("*.jsonl"))) == 2 and not list(tmp_path.rglob("*.tmp"))
    assert "Traceback" not in capsys.readouterr().err


def steps_code(records):
    return (
        "import os, json\n"
        "with open(os.environ['TRACEDIFF_STEPS'], 'a', encoding='utf-8') as log:\n"
        f"    for row in {records!r}: print(json.dumps(row), file=log)\n"
        "print(os.environ['TRACEDIFF_STEPS'])"
    )


def test_optional_language_neutral_steps_and_private_channel(tmp_path):
    steps = [
        {"node_id": "fee", "start_us": 12, "duration_us": 23, "input": 100, "output": 0},
        {
            "node_id": "bill",
            "parent_id": "fee",
            "start_us": 37,
            "duration_us": 100,
            "input": 0,
            "output": {"total": 100},
        },
    ]
    opts = ["--case", "cart", "--steps"]
    private, p = invoke(tmp_path, "meta", steps_code(steps), *opts)
    assert not Path(p.stdout.decode().strip()).exists()
    assert all(n["input"] is None and n["output"] is None for n in private["nodes"])
    a, _ = invoke(tmp_path, "A", steps_code(steps), *opts, "--io")
    steps[0]["output"] = 6
    steps[1]["input"], steps[1]["output"] = 6, {"total": 106}
    b, _ = invoke(tmp_path, "B", steps_code(steps), *opts, "--io")
    assert [n["parent_id"] for n in b["nodes"]] == [None, "process", "fee"]
    assert b["nodes"][1]["start_us"] == 12 and b["nodes"][1]["latency_ms"] == 0.023
    assert b["meta"]["duration_ms"] == b["nodes"][0]["latency_ms"]
    assert not gate(compare(a, a), "input,output,skipped")["failed"]
    assert gate(compare(private, b), "output,skipped")["failed"] == ["skipped"]
    d = compare(a, b)
    assert d["summary"]["output_drifts"] == 2 and d["diagnostics"]["same_input_drift"] == ["fee"]
    assert d["diagnostics"]["upstream_drift"] == [{"node_id": "bill", "parents": ["fee"]}]


@pytest.mark.parametrize(
    "records",
    [
        [],
        [{"node_id": "missing"}],
        [{"node_id": "x", "start_us": 0, "duration_us": -1}],
        [{"node_id": "x", "start_us": 0, "duration_us": 1, "parent_id": "missing"}],
        [{"node_id": "x", "start_us": 0, "duration_us": 1}] * 2,
        [{"node_id": "x", "start_us": 0, "duration_us": 1, "parent_id": "x"}],
    ],
)
def test_steps_require_complete_valid_events_and_graph(tmp_path, records):
    args = [
        "exec",
        "--steps",
        "--dir",
        str(tmp_path),
        "--",
        sys.executable,
        "-c",
        steps_code(records),
    ]
    assert main(args) == 2
    assert not list(tmp_path.rglob("*.jsonl")) and not list(tmp_path.rglob("*.tmp"))


def test_bad_configuration_does_not_launch_the_command(tmp_path):
    marker = tmp_path / "was-run"
    cmd = ["--", sys.executable, "-c", f"open({str(marker)!r},'w').close()"]
    for invalid in (["--io"], ["--case", " "], ["--label", "v\n2"]):
        assert main(["exec", "--dir", str(tmp_path), *invalid, *cmd]) == 2
    assert not marker.exists()


@pytest.mark.parametrize(
    "collector,io", [("exec", True), ("exec-json", False), ("exec-text", False)]
)
def test_invalid_process_stamps_rejected(run, collector, io):
    with pytest.raises(TraceError):
        compare(run(), run(measurement={"collector": collector, "lines": False, "io": io}))


def test_failed_command_before_first_step_retains_real_exit_code(tmp_path):
    run, p = invoke(tmp_path, "v", "raise SystemExit(9)", "--steps", expected=9)
    assert run["meta"]["status"] == "error" and run["meta"]["node_count"] == 1
    assert run["nodes"][0]["process"]["exit_code"] == 9
    assert b"NO_STEPS" in p.stderr


@pytest.mark.skipif(os.name == "nt", reason="negative subprocess return codes are POSIX signals")
def test_signalled_child_keeps_raw_evidence_and_shell_status(tmp_path):
    import signal

    data, _ = invoke(
        tmp_path,
        "stopped",
        "import os,signal; os.kill(os.getpid(), signal.SIGTERM)",
        expected=128 + signal.SIGTERM,
    )
    (root,) = data["nodes"]
    assert root["process"]["exit_code"] == -signal.SIGTERM and root["status"] == "error"


def test_steps_capture_partial_fields_and_dont_mask_errors(tmp_path):
    rows = [
        {"node_id": "a", "start_us": 0, "duration_us": 3, "input": 1, "output": None},
        {"node_id": "b", "start_us": 0, "duration_us": 3, "input": None},
        {
            "node_id": "c",
            "start_us": 4,
            "duration_us": 2,
            "parent_id": "a",
            "depends_on": ["b"],
            "status": "error",
            "input": 42,
            "error": "not-for-records",
        },
    ]
    run, _ = invoke(tmp_path, "v", steps_code(rows), "--steps", "--io")
    assert "not-for-records" not in json.dumps(run)
    assert run["nodes"][2]["capture_gaps"] == {"output": [""]}
    d = compare(run, run)
    assert gate(d, "error,output,skipped")["failed"] == ["error", "skipped"]
    assert d["summary"]["error"] == 1 and d["summary"]["output_drifts"] == 0


def test_new_process_cohorts_validate_without_reusing_inputs(tmp_path, capsys):
    flags = ["--case", "checkout", "--stdout", "json"]
    invoke(tmp_path, "B", "print(42)", *flags)
    invoke(tmp_path, "T", "print(42)", *flags)
    args = [
        "trends",
        "B",
        "T",
        "--dir",
        str(tmp_path / "data"),
        "--case",
        "checkout",
        "--format",
        "json",
    ]
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["timing_check"]["status"] == "unverified"
    assert data["overall"]["signal"] == "insufficient"


def test_tampered_process_identity_or_measurement_cannot_silently_score(tmp_path):
    from copy import deepcopy

    valid, _ = invoke(tmp_path, "case", "print(42)", "--stdout", "json")
    for changed in [
        {"process": {"exit_code": 7, "stdout": "json"}},
        {"process": {"exit_code": 0, "stdout": "text"}},
        {"process": {"exit_code": True, "stdout": "json"}},
        {"process": {"exit_code": 0, "stdout": "json", "extra": 1}},
        {"node_id": "other"},
        {"input": "not-observed"},
        {"start_us": 1},
        {"latency_ms": valid["meta"]["duration_ms"] + 1},
    ]:
        invalid = deepcopy(valid)
        invalid["nodes"][0].update(changed)
        with pytest.raises(TraceError, match="invalid process"):
            compare(valid, invalid)


@pytest.mark.parametrize("mode", ["text", "json"])
def test_reject_process_line_profiles_and_sampling_knobs(run, mode):
    stamp = {"collector": "exec-" + mode, "lines": False, "io": True}
    for bad in [{"lines": True}, {"io_limit": 8}, {"max_chars": 64}]:
        with pytest.raises(TraceError, match="invalid measurement"):
            compare(run(), run(measurement={**stamp, **bad}))


def test_missing_step_input_or_invalid_step_parent_never_silently_uses_metadata(tmp_path):
    rows = [{"node_id": "b", "start_us": 0, "duration_us": 2, "parent_id": None}]
    args = ["exec", "--steps", "--dir", str(tmp_path), "--", sys.executable, "-c", steps_code(rows)]
    assert main(args) == 2
    assert not list(tmp_path.rglob("*.jsonl"))


def test_stdout_json_must_be_browser_representable(tmp_path):
    code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    for i, raw in enumerate((b'{"amount":9007199254740993}', b'{"\\ud800":1}', b'{"x":1e999}')):
        run, p = invoke(tmp_path, str(i), code, "--stdout", "json", stdin=raw)
        assert p.stdout == raw
        assert run["nodes"][0]["capture_gaps"]["output"] == [""]
        assert gate(compare(run, run), "output,skipped")["failed"] == ["skipped"]


@pytest.mark.parametrize("field", ["input", "output"])
def test_step_unsafe_number_does_not_hide_an_independent_value(tmp_path, field):
    step = {
        "node_id": "invoice",
        "start_us": 0,
        "duration_us": 1,
        "input": None,
        "output": None,
        field: {"id": 2**53 + 1, "price": 600},
    }
    run, _ = invoke(tmp_path, "A", steps_code([step]), "--steps", "--io")
    node = run["nodes"][1]
    assert node["capture_gaps"] == {field: ["/id"]}
    assert node[field]["price"] == 600
    assert str(2**53 + 1) not in json.dumps(node)
    assert gate(compare(run, run), "input,output,skipped")["skipped"] == [field]


def test_step_summary_is_bounded_and_keeps_late_failures(tmp_path):
    rows = [{"node_id": f"job-{i:03}", "start_us": 0, "duration_us": i} for i in range(150)]
    opts = ["--case", "batch", "--steps"]
    first, p = invoke(tmp_path, "before", steps_code(rows), *opts)
    rows[-1]["status"] = "error"
    second, q = invoke(tmp_path, "after", steps_code(rows), *opts)
    for result in (p, q):
        assert len(result.stderr.splitlines()) < 60
        assert b"omitted" in result.stderr
    assert b"job-149" in q.stderr
    assert len(first["nodes"]) == len(second["nodes"]) == 151
    assert gate(compare(first, second), "error")["failed"] == ["error"]


@pytest.mark.parametrize("mode", [(), ("--stdout", "json")])
def test_command_scanning_its_inputs_does_not_see_a_pending_trace(tmp_path, mode):
    (tmp_path / "sample.txt").write_text("bill")
    code = "import json, os;print(json.dumps(sorted(os.listdir('.'))))"
    for label in ("before", "after"):
        native = subprocess.check_output([sys.executable, "-c", code], cwd=tmp_path, timeout=10)
        _, actual = invoke(tmp_path, label, code, *mode)
        assert actual.stdout == native
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize("kind", ["exec", "run"])
def test_invalid_trace_destination_fails_before_a_real_workload(tmp_path, kind):
    entry = tmp_path / "job.py"
    (tmp_path / "invalid").write_text("ordinary file")
    marker = tmp_path / "started"
    entry.write_text(f"open({str(marker)!r},'w').close()")
    args = ["--", sys.executable, str(entry)] if kind == "exec" else [str(entry)]
    assert main([kind, "--dir", str(tmp_path / "invalid" / "data"), *args]) == 2
    assert not marker.exists()


@pytest.mark.parametrize(
    "raw",
    [b"1e-1000", b"0.10000000000000001", b"9007199254740990.1", b"1e-" + b"9" * 40, b"1" * 5000],
)
def test_stdout_json_does_not_round_distinct_financial_values_into_equality(tmp_path, raw):
    command = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    run, p = invoke(tmp_path, "v", command, "--stdout", "json", stdin=raw)
    assert p.stdout == raw
    assert run["nodes"][0]["capture_gaps"]["output"] == [""]
    assert run["nodes"][0]["capture_warnings"] == ["UNSAFE_NUMBER"]
    assert gate(compare(run, run), "output,skipped")["failed"] == ["skipped"]


def test_decimal_step_gaps_keep_exact_siblings_and_do_not_rewrite_stdout(tmp_path):
    code = (
        "import os\n"
        "with open(os.environ['TRACEDIFF_STEPS'],'a') as f:\n"
        '    print(\'{"node_id":"amount","start_us":0,"duration_us":0,"input":1.000,'
        '"output":{"tax":1e-401,"price":1.25,"rate":1.00e-1}}\',file=f)\n'
        "print('unchanged')\n"
    )
    run, result = invoke(tmp_path, "A", code, "--steps", "--io")
    assert result.stdout.strip() == b"unchanged"
    row = run["nodes"][1]
    assert row["capture_gaps"] == {"output": ["/tax"]}
    assert row["input"] == 1 and row["output"] == {"tax": None, "price": 1.25, "rate": 0.1}
    assert gate(compare(run, run), "input,output,skipped")["skipped"] == ["output"]


@pytest.mark.parametrize("size,exit_code", [(65536, 0), (65537, 0), (2**21, 19)])
def test_tee_boundary_and_large_output_preserve_bytes_and_status(tmp_path, size, exit_code):
    code = f"import sys; sys.stdout.buffer.write(b'z'*{size}); sys.exit({exit_code})"
    run, result = invoke(tmp_path, "v", code, "--stdout", "text", expected=exit_code)
    assert result.stdout == b"z" * size
    (row,) = run["nodes"]
    assert row["process"]["exit_code"] == exit_code
    if exit_code:
        assert row["status"] == "error" and row["output"] is None
    elif size > 65536:
        assert row["capture_warnings"] == ["STDOUT_TOO_LARGE"]
        assert gate(compare(run, run), "output,skipped")["failed"] == ["skipped"]
    else:
        assert row["output"].encode() == result.stdout


def test_stdout_tee_retries_short_writes(monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace

    from tracediff import command

    class ShortSink(BytesIO):
        def write(self, chunk):
            return super().write(chunk[:37])

    sink = ShortSink()
    monkeypatch.setattr(command, "sys", SimpleNamespace(stdout=SimpleNamespace(buffer=sink)))
    data = b"abc" * 25000
    args = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'abc' * 25000)"]
    code, _, saved = command._run(args, None, True)
    assert code == 0 and saved == data[: command.MAX_STDOUT + 1]
    assert sink.getvalue() == data


@pytest.mark.parametrize("written", [0, None])
def test_stdout_tee_never_claims_success_if_sink_stalls(monkeypatch, written):
    from types import SimpleNamespace

    from tracediff import command

    sink = SimpleNamespace(write=lambda chunk: written, flush=lambda: None)
    monkeypatch.setattr(command, "sys", SimpleNamespace(stdout=SimpleNamespace(buffer=sink)))
    with pytest.raises(OSError):
        command._run([sys.executable, "-c", "print(1)"], None, True)
