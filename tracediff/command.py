"""Run a trusted command directly; optional steps are application observations, not guesses."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from .engine import TraceError, compare
from .engine.validation import MAX_NODES
from .report import gate, report
from .sdk.serializer import Snapshot, capture_fields
from .storage import load_run
from .storage.reader import MAX_BYTES, UNSAFE_NUMBER, parse_record, parse_value
from .storage.repository import Catalog
from .storage.writer import RunWriter, trace_dir, write_all

MAX_STDOUT = 64 * 1024
SUMMARY_ROWS = 40


def _run(argv, env, capture):
    """Default: native descriptors. Opt-in tee: retain at most limit + one byte."""
    saved = bytearray()
    start = time.perf_counter_ns()
    with subprocess.Popen(argv, env=env, stdout=subprocess.PIPE if capture else None) as child:
        try:
            if child.stdout is not None:
                while chunk := child.stdout.read1(MAX_STDOUT):
                    write_all(sys.stdout.buffer, chunk)
                    sys.stdout.buffer.flush()
                    saved.extend(chunk[: MAX_STDOUT + 1 - len(saved)])
            code = child.wait()
        except BaseException:
            if child.poll() is None:
                child.kill()
            raise
    return code, (time.perf_counter_ns() - start) // 1000, bytes(saved)


def _portable_json(value):
    # parse_value marked numbers that would lose precision. Malformed
    # Unicode can also fail publication; reject it before writing the trace.
    if isinstance(value, dict):
        return all(_portable_json(k) and _portable_json(v) for k, v in value.items())
    if isinstance(value, list):
        return all(map(_portable_json, value))
    if isinstance(value, str):
        value.encode("utf-8")
    return value is not UNSAFE_NUMBER


def _stdout(raw, mode):
    if len(raw) > MAX_STDOUT:
        return None, {"output": [""]}, ["STDOUT_TOO_LARGE"]
    try:
        value = parse_value(raw, portable=True) if mode == "json" else raw.decode("utf-8")
        if mode == "json" and not _portable_json(value):
            return None, {"output": [""]}, ["UNSAFE_NUMBER"]
    except (ValueError, RecursionError, OverflowError):
        return None, {"output": [""]}, ["INVALID_STDOUT"]
    snapshot = Snapshot("full", (), MAX_STDOUT + 1)
    out = snapshot.take(value, "output")
    return out, snapshot.gaps, sorted(snapshot.warnings)


def _process(args, identity, code, duration, raw):
    output = error = None
    gaps, warnings = {}, []
    if code:
        reason = f"signal {-code}" if code < 0 else f"exit code {code}"
        error = {"type": "ProcessExit", "message": reason, "stack": "[omitted]"}
    elif args.stdout:
        output, gaps, warnings = _stdout(raw, args.stdout)
    elif not args.steps:
        warnings = ["METADATA_ONLY"]
    return {
        **identity,
        "type": "node",
        "node_id": "process",
        "name": "Process",
        "parent_id": None,
        "start_us": 0,
        "latency_ms": duration / 1000,
        "status": "error" if code else "ok",
        "error": error,
        "input": None,
        "output": output,
        "process": {"exit_code": code, "stdout": args.stdout},
        **({"capture_gaps": gaps} if gaps else {}),
        **({"capture_warnings": warnings} if warnings else {}),
    }


def _step(identity, event, elapsed_us, capture):
    start, duration = event.get("start_us"), event.get("duration_us")
    status = event.get("status", "ok")
    if (
        not {"node_id", "start_us", "duration_us"} <= event.keys()
        or event["node_id"] == "process"
        or event.get("parent_id", "process") is None
        or type(start) is not int
        or type(duration) is not int
        or min(start, duration) < 0
        or start + duration > elapsed_us
        or status not in ("ok", "error")
    ):
        raise TraceError(
            "INVALID_STEP", "Expected a unique step with integer microseconds inside the run"
        )
    failed = status == "error"
    inp, out, gaps, warnings = capture_fields(event, capture, failed)
    return {
        **identity,
        "type": "node",
        "node_id": event["node_id"],
        "name": event.get("name", event["node_id"]),
        "parent_id": event.get("parent_id", "process"),
        "depends_on": event.get("depends_on", []),
        "start_us": start,
        "latency_ms": duration / 1000,
        "status": status,
        "error": {"type": "StepError", "message": "[omitted]", "stack": "[omitted]"}
        if failed
        else None,
        "input": inp,
        "output": out,
        **({"capture_gaps": gaps} if gaps else {}),
        **({"capture_warnings": warnings} if warnings else {}),
    }


def _append_steps(writer, path, elapsed_us, capture, exit_code):
    if path.is_symlink() or not path.is_file():
        raise TraceError("INVALID_STEPS")
    total = 0
    with path.open("rb") as stream:
        while line := stream.readline(MAX_BYTES + 1):
            total += len(line)
            if total > MAX_BYTES:
                raise TraceError("RUN_TOO_LARGE")
            if len(writer.skeleton) >= MAX_NODES:
                raise TraceError("INVALID_NODE_COUNT")
            event = parse_record(line, len(writer.skeleton), portable=True)
            writer.append(_step(writer.identity, event, elapsed_us, capture))
    if not total:
        if exit_code:
            print("NO_STEPS: command failed before recording any steps", file=sys.stderr)
        else:
            raise TraceError("NO_STEPS", "Write events to TRACEDIFF_STEPS or omit --steps")


def _summary(writer, catalog, prior):
    current = load_run(writer.path)
    m = current["meta"]
    print(f"\nTraceDiff · {m['version']} · {m['duration_ms']} ms · {m['status']}", file=sys.stderr)
    root, *steps = current["nodes"]
    if root.get("capture_gaps"):
        print("Incomplete stdout:", ", ".join(root["capture_warnings"]), file=sys.stderr)
    if not prior:
        steps.sort(key=lambda n: n["status"] != "error")
        for n in steps[:SUMMARY_ROWS]:
            print(f"  {n['node_id']} · {n['latency_ms']} ms · {n['status']}", file=sys.stderr)
        _omitted(len(steps))
    if prior:
        try:
            d = compare(catalog.get(prior["run_id"]), current)
            print("Compared with", prior["version"], file=sys.stderr)
            d["gate"] = gate(d)
            # Only the automatic terminal preview is bounded. Full reports
            # and gates use every step, including errors late in a large DAG.
            nodes = sorted(
                d["nodes"],
                key=lambda n: (
                    n["status"] != "error",
                    not n["io_diff"]["output_changed"],
                    n["status"] == "unchanged",
                ),
            )
            leads = d["diagnostics"]["same_input_drift"]
            preview = {
                **d,
                "nodes": nodes[:SUMMARY_ROWS],
                "diagnostics": {**d["diagnostics"], "same_input_drift": leads[:SUMMARY_ROWS]},
            }
            print(report(preview), file=sys.stderr)
            _omitted(len(nodes))
            if d["summary"]["output_drifts"]:
                print(
                    "Confirmed output changed on",
                    d["summary"]["output_drifts"],
                    "node(s)",
                    file=sys.stderr,
                )
        except TraceError as exc:
            print("Previous run unavailable:", exc.code, file=sys.stderr)
    print("Trace:", writer.path, file=sys.stderr)


def _omitted(count):
    if count > SUMMARY_ROWS:
        print(
            f"  {count - SUMMARY_ROWS} rows omitted from preview; open the full trace for details.",
            file=sys.stderr,
        )


def execute(args, *, warning=None, env=None):
    argv = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not argv or not argv[0]:
        raise TraceError("MISSING_COMMAND", "Use tracediff exec -- PROGRAM [ARG ...]")
    if args.io and not args.steps:
        raise TraceError("INVALID_CAPTURE", "Use --steps --io or --stdout text|json")
    case = args.case
    if case is None:
        fingerprint = hashlib.sha256(b"\0".join(map(os.fsencode, argv))).hexdigest()[:16]
        case = "command-" + fingerprint
    label = "run-" + uuid.uuid4().hex[:10] if args.label is None else args.label
    folder = trace_dir(args.dir, for_write=True)
    catalog = Catalog(folder)
    prior = next((m for m in catalog.rows if m["case_id"] == case), None)
    mode = "exec-steps" if args.steps else "exec-" + args.stdout if args.stdout else "exec"
    writer = RunWriter(label, case, folder, collector=mode, io=bool(args.stdout or args.io))
    writer.preflight()
    try:
        with TemporaryDirectory(prefix="tracediff-") if args.steps else nullcontext() as temp:
            if temp:
                path = Path(temp) / "steps.jsonl"
                path.touch(mode=0o600)
                env = {
                    **(os.environ if env is None else env),
                    "TRACEDIFF_STEPS": str(path),
                    "TRACEDIFF_STEP_IO": str(int(args.io)),
                }
            code, us, raw = _run(argv, env, args.stdout)
            writer.start()
            process = _process(args, writer.identity, code, us, raw)
            if warning:
                process.setdefault("capture_warnings", []).append(warning)
            writer.append(process)
            if temp:
                _append_steps(writer, path, us, args.io, code)
        writer.finish("error" if code else "ok", duration_ms=us / 1000)
    except KeyboardInterrupt:
        writer.abort()
        return 130
    except BaseException:
        writer.abort()
        raise
    _summary(writer, catalog, prior)
    return code if code >= 0 else 128 - code
