"""Trace selected Python project frames with bounded, per-function aggregation."""

from __future__ import annotations

import dis
import inspect
import os
import sys
import time
import traceback
from collections import Counter
from threading import get_ident

from ..engine import TraceError, compare
from ..engine.measurement import DEFAULT_IO_LIMIT
from ..engine.source_diff import uncovered
from ..errors import error_details, exception_traceback, is_exception_kind
from ..sdk.arguments import business_args
from ..sdk.serializer import Snapshot
from ..storage import load_run
from ..storage.repository import Catalog
from ..storage.writer import RunWriter, trace_dir
from .environment import script_environment
from .hits import ExecutionMonitor, release_inherited_monitors
from .sources import SourceIndex, digest

MAX_INTERVALS = 128
_SUSPENDABLE = inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR | inspect.CO_COROUTINE


def _detach_profiler():
    # Do not charge every call or line event for a PID lookup, or retain
    # per-run observers in fork callbacks. Leave other tracing tools alone.
    if type(sys.gettrace()) is Profiler:
        sys.settrace(None)
    release_inherited_monitors()


def _failure(exc):
    if is_exception_kind(exc, StopIteration, StopAsyncIteration, GeneratorExit, SystemExit):
        return None
    return exc


def _active_failure():
    # Await completion raises StopIteration even in a finally block. The
    # interpreter still knows which exception is being handled by that frame.
    return _failure(sys.exc_info()[1])


def _ms(ns):
    return round(ns / 1e6, 3)


class Function:
    def __init__(self, symbol, stamp):
        self.symbol = symbol
        self.first = stamp
        self.parents = Counter()
        self.calls = self.depth = self.outer = self.inclusive = self.own = self.maximum = 0
        self.intervals = []
        self.call_us = []
        self.max_call = 1
        self.lines = {}
        self.hit_lines = None
        self.line_code = None
        self.pairs = []
        self.failure = None
        self.notices = set()

    def emit(self, identity, parents, with_io):
        s = self.symbol
        profile = {
            "file": s["file"],
            "scope": s["scope"],
            "line": s["line"],
            "end_line": s["end_line"],
            "code_hash": s["hash"],
            "calls": self.calls,
            "self_ms": _ms(self.own),
            "mean_ms": _ms(self.inclusive / self.calls),
            "max_ms": _ms(self.maximum),
            "max_call": self.max_call,
            "call_us": self.call_us,
            "intervals": self.intervals,
            "callers": dict(self.parents),
            "line_metrics": [
                [no, hits, round(duration / 1000)]
                for no, (hits, duration) in sorted(self.lines.items())
            ],
            "io_count": len(self.pairs),
        }

        if self.hit_lines is not None:
            profile["hit_lines"] = sorted(self.hit_lines)

        if self.line_code is not None:
            # Do this once after the timed workload, not on every trace event.
            # Folded constants and continuation lines may have no instruction
            # at their physical location on this interpreter.
            possible = {no for start, end, no in self.line_code.co_lines() if start < end}
            unknown = sorted(
                {line[0] for line in s["lines"]}
                - possible
                - self.lines.keys()
                - (self.hit_lines or set())
            )
            if unknown:
                profile["unobservable_lines"] = unknown

        def samples(i):
            values = [p[i] for p in self.pairs]
            return values[0] if len(values) == 1 else values if values else None

        row = {
            **identity,
            "type": "node",
            "node_id": s["id"],
            "name": s["name"],
            "parent_id": parents[0] if parents else None,
            "depends_on": parents[1:],
            "start_us": self.first // 1000,
            "latency_ms": _ms(self.outer),
            "input": samples(0),
            "output": None if self.failure else samples(1),
            "status": "error" if self.failure else "ok",
            "error": self.failure,
            "profile": profile,
        }
        # Gaps follow call entry order even for recursion / interleaved awaits.
        gaps = {}
        for i, (_, _, losses) in enumerate(self.pairs):
            for field, pointers in losses.items():
                if field == "output" and self.failure:
                    continue
                prefix = f"/{i}" if len(self.pairs) > 1 else ""
                gaps.setdefault(field, []).extend(prefix + p for p in pointers)
        if gaps:
            row["capture_gaps"] = gaps
        if not with_io:
            self.notices.add("METADATA_ONLY")
        elif s["scope"] == "function" and self.calls > len(self.pairs):
            self.notices.add("SAMPLED_IO")
        if self.notices:
            row["capture_warnings"] = sorted(self.notices)
        return row


class Profiler:
    """Record main-thread Python execution. Active segments exclude yield/await suspension."""

    def __init__(
        self, index, with_io, lines, observe=None, io_limit=DEFAULT_IO_LIMIT, *, monitor=None
    ):
        self.monitor = monitor
        self.owner = get_ident()
        self.io_limit = io_limit
        self.observe = observe
        self.index = index
        self.with_io = with_io
        # A sampled argument can be repeated in the same error at several
        # stack levels. Keep a bounded filter just for this run's diagnostics.
        self.error_filter = Snapshot("full", (), 4096) if with_io else None
        self.sample_limited = False
        self.lines = lines
        self.stats = {}
        self.stack = []
        # Keep only state, never strong references to suspended frames/generators.
        self.suspended = {}
        self.overhead = 0
        self.start = 0

    def _key(self, code):
        # Different files can contain equal code objects (e.g. matching implementations).
        # co_filename is not part of code equality. Never merge them.
        # The source index is already a dictionary. A second cache would
        # retain a key for every untracked dynamic filename for the entire run.
        first = 1 if code.co_name == "<module>" else code.co_firstlineno
        return self.index.lookup.get((code.co_filename, code.co_name, first))

    def _reraised(self, code, offset, exc):
        # An interpreter-wide event also fires in workers and library frames.
        # Never attach their failures to the caller on the tracked stack.
        if get_ident() != self.owner or not self.stack:
            return
        state = self.stack[-1]
        if state["frame"].f_code is not code:
            return
        start = time.perf_counter_ns()
        try:
            state["exception"] = self._diagnostic(_failure(exc))
        finally:
            self.overhead += time.perf_counter_ns() - start

    def __call__(self, frame, event, arg):
        if event == "call":
            key = self._key(frame.f_code)
            if not key:
                return None
        elif event not in ("line", "return", "exception", "opcode"):
            return self
        start = time.perf_counter_ns()
        now = start - self.start - self.overhead
        try:
            if event == "call":
                frame.f_trace_lines = self.lines
                self._enter(key, frame, now)
            elif self.stack and self.stack[-1]["frame"] is frame:
                state = self.stack[-1]
                step = state["step"]
                if event == "line":
                    if state["throw_at"] is not None:
                        # The generator entered a handler, possibly looping
                        # back to yield None at the very same offset.
                        state["throw_at"] = None
                        if not self.lines:
                            frame.f_trace_lines = False
                            return self
                    self._tick(state, now)
                    line = frame.f_lineno
                    metric = step.lines.get(line)
                    if metric is None:
                        metric = step.lines[line] = [0, 0]
                    metric[0] += 1
                    state["metric"] = metric
                elif event == "exception":
                    exc = arg[1]
                    state["closing"] = is_exception_kind(exc, GeneratorExit)
                    if is_exception_kind(exc, StopIteration, StopAsyncIteration):
                        state["exception"] = self._diagnostic(_active_failure())
                    else:
                        if (
                            sys.exc_info()[1] is not None
                            and not frame.f_trace_opcodes
                            and not (self.monitor and self.monitor.watch_reraises(self._reraised))
                        ):
                            # A handled inner exception can give way to the
                            # original failure (or normal exit) without another
                            # trace event. Use opcodes only on older interpreters
                            # or when the optional RERAISE event is unavailable.
                            frame.f_trace_opcodes = True
                            if sys.version_info[:2] == (3, 12) and sys.gettrace() is self:
                                # 3.12 configures opcode events at settrace time.
                                # Re-arm our own tracer for this frame; restarting
                                # all monitoring events would affect other tools.
                                sys.settrace(None)
                                sys.settrace(self)
                        if is_exception_kind(exc, GeneratorExit, SystemExit):
                            state["exception"] = None
                            return self
                        state["exception"] = self._diagnostic(exc, arg[2])
                        pos = frame.f_lasti
                        if pos >= 0 and dis.opname[frame.f_code.co_code[pos]] in (
                            "YIELD_VALUE",
                            "YIELD_FROM",
                            "RESUME",
                        ):
                            # A throw at the suspension point can unwind with
                            # the same opcode as a successful yield.
                            state["throw_at"] = pos
                            frame.f_trace_lines = True
                elif event == "opcode":
                    code, pos = frame.f_code.co_code, frame.f_lasti
                    # RERAISE 1 restores a saved instruction pointer after
                    # POP_EXCEPT; the active exception has already changed.
                    if code[pos + 1] == 0 and dis.opname[code[pos]] in ("RERAISE", "RAISE_VARARGS"):
                        state["exception"] = self._diagnostic(_active_failure())
                    elif sys.exc_info()[1] is None:
                        frame.f_trace_opcodes = False
                elif event == "return":
                    self._leave(state, frame, arg, now)
        finally:
            self.overhead += time.perf_counter_ns() - start
        return self

    def _tick(self, state, now):
        elapsed = now - state["last"]
        state["step"].own += elapsed
        if state["metric"] is not None:
            state["metric"][1] += elapsed
        state["last"] = now

    def _enter(self, key, frame, now):
        step = self.stats.get(key)
        if step is None:
            step = self.stats[key] = Function(self.index.symbols[key], now)
            if self.lines or self.observe is not None:
                step.line_code = frame.f_code
        if self.observe is not None:
            self.observe(frame.f_code, step)
        resumed = self.suspended.pop(id(frame), None) if self.suspended else None
        if self.stack:
            parent = self.stack[-1]
            self._tick(parent, now)
            if resumed is None:
                step.parents[parent["step"].symbol["id"]] += 1
        step.depth += 1
        if resumed is not None:
            # Restoring here avoids keeping a traceback (and its suspended
            # frame) alive between calls to send()/next().
            resumed.update(
                frame=frame,
                start=now,
                last=now,
                closing=False,
                exception=self._diagnostic(_active_failure()),
            )
            self.stack.append(resumed)
            return
        step.calls += 1
        if step.calls <= MAX_INTERVALS:
            step.call_us.append(0)
        snap = None
        pair = None
        # Module/class frames may return an implicit None or a __class__
        # cell. Neither is a captured business result.
        if self.with_io and step.symbol["scope"] == "function" and step.calls <= self.io_limit:
            code = frame.f_code
            n = (
                code.co_argcount
                + code.co_kwonlyargcount
                + bool(code.co_flags & 4)
                + bool(code.co_flags & 8)
            )
            names = code.co_varnames[:n]
            snap = Snapshot("full", (), 4096, redactions=self.error_filter.redactions)
            values = frame.f_locals
            args = {k: values[k] for k in names if k in values}
            inputs = snap.take(business_args(args, code), "input")
            step.notices.update(snap.warnings)
            pair = [inputs, None, snap.gaps]
            step.pairs.append(pair)
            if code.co_flags & (inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR):
                step.notices.add("GENERATOR_OUTPUT_OMITTED")
        elif self.with_io and step.symbol["scope"] == "function":
            self.sample_limited = True
        self.stack.append(
            {
                "frame": frame,
                "step": step,
                "start": now,
                "last": now,
                "metric": None,
                "exception": None,
                "closing": False,
                "throw_at": None,
                "elapsed": 0,
                "ordinal": step.calls,
                "snapshot": snap,
                "pair": pair,
            }
        )

    def _leave(self, state, frame, arg, now):
        self._tick(state, now)
        self.stack.pop()
        if self.stack:
            self.stack[-1]["last"] = now
        step = state["step"]
        step.depth -= 1
        span = now - state["start"]
        state["elapsed"] += span
        step.inclusive += span
        if state["elapsed"] > step.maximum:
            step.maximum = state["elapsed"]
            step.max_call = state["ordinal"]
        if state["ordinal"] <= MAX_INTERVALS:
            step.call_us[state["ordinal"] - 1] = round(state["elapsed"] / 1000)
        if step.depth == 0:
            step.outer += span
            if len(step.intervals) < MAX_INTERVALS:
                step.intervals.append([state["start"] // 1000, round(span / 1000)])
        # Ordinary successful calls cannot suspend. Avoid decoding bytecode
        # on the hottest path (e.g. a per-row transform in a data pipeline).
        exc = state["exception"]
        if exc is not None or frame.f_code.co_flags & _SUSPENDABLE:
            code, pos = frame.f_code.co_code, frame.f_lasti
            opcode = dis.opname[code[pos]] if pos >= 0 else ""
            # CPython 3.10 leaves f_lasti before YIELD_FROM, 3.13 at the following
            # RESUME. Other supported releases point directly at the yield.
            suspended = opcode.startswith("YIELD")
            if sys.version_info[:2] == (3, 10) and 0 <= pos < len(code) - 2:
                suspended |= dis.opname[code[pos + 2]] == "YIELD_FROM"
            if opcode == "RESUME" and pos >= 2:
                suspended |= dis.opname[code[pos - 2]] == "YIELD_VALUE"
            if suspended and not state["closing"] and state["throw_at"] != pos:
                state["exception"] = None
                state.pop("frame")
                self.suspended[id(frame)] = state
                return
            if exc is not None and not opcode.startswith("RETURN"):
                step.failure = exc
        snap = state["snapshot"]
        if snap:
            if "GENERATOR_OUTPUT_OMITTED" not in step.notices:
                state["pair"][1] = snap.take(arg, "output")
                if snap.redactions.known or snap.redactions.overflow:
                    state["pair"][0] = snap.scrub(state["pair"][0], "input")
            step.notices.update(snap.warnings)

    def _diagnostic(self, exc, tb=None):
        # Retaining the exception or traceback until frame exit delays object
        # finalization inside an except block and can change program output.
        if exc is None:
            return None

        if self.sample_limited:
            # An unsampled call's arguments are unknown. Do not read them or
            # reintroduce them through a descendant or propagating traceback.
            if any(state["ordinal"] > self.io_limit for state in self.stack):
                return error_details(exc, None)
            for frame, _ in traceback.walk_tb(tb if tb is not None else exception_traceback(exc)):
                step = self.stats.get(self._key(frame.f_code))
                if step is not None and step.calls > self.io_limit:
                    return error_details(exc, None)

        def location(code):
            symbol = self.index.symbols.get(self._key(code))
            return (symbol["file"], symbol["name"]) if symbol else None

        return error_details(exc, self.error_filter, location=location, stack_limit=32768, tb=tb)

    def record(self, writer):
        order = {k: i for i, k in enumerate(self.stats)}
        for suspended in self.suspended.values():
            suspended["step"].notices.add("SUSPENDED")
        # Start with forward edges, then keep late callers unless the edge
        # closes a recursion cycle. A shared leaf may have many valid parents.
        children = {k: set() for k in self.stats}
        incoming = {k: [] for k in self.stats}
        later = []
        for k, step in self.stats.items():
            for parent in step.parents:
                if order[parent] < order[k]:
                    incoming[k].append(parent)
                    children[parent].add(k)
                elif parent != k:
                    later.append((parent, k))
        for parent, k in later:
            queue = [k]
            seen = set()
            while queue:
                current = queue.pop()
                if current == parent:
                    break
                if current not in seen:
                    seen.add(current)
                    queue.extend(children[current])
            else:
                children[parent].add(k)
                incoming[k].append(parent)
        for k, step in self.stats.items():
            row = step.emit(writer.identity, incoming[k], self.with_io)
            if k == self.index.root_key:
                row["source_format"] = "logical-v1"
                row["source_index"] = [
                    self.index.symbols[name] for name in sorted(self.index.symbols)
                ]
            writer.append(row)


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_detach_profiler)


def case_id(args, index):
    return args.case or index.entry.relative_to(index.root).as_posix() + (
        "@" + digest(args.arguments)[:8] if args.arguments else ""
    )


def execute(args, *, startup=None):
    original_hook = sys.excepthook
    try:
        with ExecutionMonitor() as monitor:
            return _execute(args, monitor, startup)
    finally:
        sys.excepthook = original_hook


def _display_exception(exc, tb):
    # Use the target's hook once, just as an unhandled exception in a native
    # script would. A failed hook should not erase the original failure.
    try:
        sys.excepthook(type(exc), exc, tb)
    except BaseException as hook_error:
        print("Error in sys.excepthook:", file=sys.stderr)
        sys.__excepthook__(type(hook_error), hook_error, exception_traceback(hook_error))
        print("\nOriginal exception was:", file=sys.stderr)
        sys.__excepthook__(type(exc), exc, tb)


def _execute(args, monitor, startup):
    observe = monitor.line_hits() if args.hits else None
    index = SourceIndex(args.script, args.root, args.source)
    stamp = index.stamp()
    case = case_id(args, index)
    directory = trace_dir(args.dir, for_write=True)
    catalog = Catalog(directory)
    prior = next((m for m in catalog.rows if m["case_id"] == case), None)
    writer = RunWriter(
        args.label or index.version,
        case,
        directory,
        collector="settrace+monitoring" if args.hits else "settrace",
        io=args.io,
        lines=args.lines,
    )
    limit = args.io_limit or DEFAULT_IO_LIMIT
    if limit != DEFAULT_IO_LIMIT:
        writer.measurement["io_limit"] = limit
    observer = Profiler(index, args.io, args.lines, observe, limit, monitor=monitor)
    writer.preflight()
    old_trace = sys.gettrace()
    result = 0
    try:
        prefix = directory / (".bytecode-" + writer.run_id)
        try:
            with script_environment(index, args, prefix, startup) as (code, namespace):
                observer.start = time.perf_counter_ns()
                sys.settrace(observer)
                try:
                    exec(code, namespace)
                finally:
                    sys.settrace(old_trace)
                    elapsed = _ms(time.perf_counter_ns() - observer.start)
        except SystemExit as exc:
            exit_code = SystemExit.code.__get__(exc)
            if issubclass(type(exit_code), int):
                result = int.__int__(exit_code)
            elif exit_code is not None:
                result = 1
                print(exit_code, file=sys.stderr)
        except BaseException as exc:
            if not observer.start:
                raise
            result = 130 if is_exception_kind(exc, KeyboardInterrupt) else 1
            tb = exception_traceback(exc)
            for frame, _ in traceback.walk_tb(tb):
                key = observer._key(frame.f_code)
                if key in observer.stats:
                    observer.stats[key].failure = observer._diagnostic(exc)
            # Only the terminal should format a user-defined exception, once,
            # as in native Python. Do not include this runner's exec() frame.
            _display_exception(exc, tb.tb_next if tb else None)
        # A forked worker can also unwind through this entry point. It
        # must preserve its exit code without publishing a second report.
        if not writer.owned_by_current_process():
            return result
        if not observer.stats:
            raise TraceError("NO_FRAMES", "No script frames recorded")
        if index.stamp() != stamp:
            raise TraceError("SOURCE_CHANGED", "Source changed during execution. Run again.")
        writer.start()
        observer.record(writer)
        writer.finish("error" if result else "ok", duration_ms=elapsed)
    except BaseException:
        writer.abort()
        raise
    current = load_run(writer.path)
    report_execution(current, catalog, prior, writer.path)
    return result


def report_execution(current, catalog, prior, path):
    def say(*values):
        print(*values, file=sys.stderr)

    meta = current["meta"]
    say(f"\nTraceDiff · {meta['version']} · {meta['duration_ms']} ms · {meta['status']}")
    say("Step                               Calls      Total ms       Self ms       Mean ms")
    for n in sorted(current["nodes"], key=lambda x: -x["profile"]["self_ms"])[:40]:
        p = n["profile"]
        say(
            f"{n['name'][:32]:32} {p['calls']:7d} {n['latency_ms']:13.3f} {p['self_ms']:13.3f} {p['mean_ms']:13.3f}"
        )
    sampled = [n for n in current["nodes"] if "SAMPLED_IO" in n.get("capture_warnings", ())]
    if sampled:
        say(
            "Partial I/O:",
            len(sampled),
            "function(s); first",
            meta["measurement"].get("io_limit", DEFAULT_IO_LIMIT),
            "calls only. Use --io-limit or isolate the case.",
        )
    if prior:
        try:
            data = compare(catalog.get(prior["run_id"]), current)
            say("Compared with", prior["version"])
            if "SOURCE_INDEX_MISMATCH" in data["warnings"]:
                say(
                    "Source fingerprints differ in format. Recapture both sides before checking edits."
                )
            if data["timing_check"]["status"] == "incomparable":
                say("Timing comparison skipped:", ", ".join(data["warnings"]))
            for n in data["nodes"]:
                if n["io_diff"]["output_changed"]:
                    say(
                        f"  output changed · {n['name']} · {len(n['io_diff']['output_ops'])} edit(s)"
                    )
            for edit in data["code_changes"][:40]:
                marker = "observed" if edit["executed_after"] else "not observed"
                if edit["executed_after"] and uncovered(edit):
                    marker = (
                        f"{len(edit['hit_after'])}/{len(edit['after_lines'])} lines hit"
                        if edit["hit_after"]
                        else "no line hit"
                    )
                if edit.get("unknown_after"):
                    marker = (
                        marker + " · " if uncovered(edit) else ""
                    ) + "some line evidence unavailable"
                loc = edit["after_lines"] or edit["before_lines"]
                pair = next((n for n in data["nodes"] if n["node_id"] == edit["node_id"]), None)
                delta = pair and pair["latency"]["delta_ms"]
                if pair and pair["latency"]["trend"] == "incomparable":
                    delta = None
                change = f" · {delta:+.3f} ms" if delta is not None else ""
                say(
                    f"  {edit['kind']} · {edit['name']} · {edit['file']}:{','.join(map(str, loc[:12]))} · {marker}{change}"
                )
        except TraceError as exc:
            say("Previous run unavailable:", exc.code)
    say("Trace:", path)
