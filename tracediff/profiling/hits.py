"""Low-overhead line presence, not hit counts, branch coverage or timings."""

import sys
import threading
from contextlib import ExitStack, contextmanager

from ..engine import TraceError

# At most two in-use slots. Do not register a process-wide fork hook per run:
# a hook cannot be removed, and would retain every observed code object.
_monitors = set()


def release_inherited_monitors():
    for cleanup in tuple(_monitors):
        cleanup.close()


def require_monitoring():
    monitor = getattr(sys, "monitoring", None)
    if monitor is None:
        raise TraceError(
            "HITS_UNAVAILABLE",
            "--hits requires Python 3.12+ with sys.monitoring. Use --lines instead.",
        )
    return monitor


@contextmanager
def line_hits():
    monitor = require_monitoring()
    # Tool slots 0, 1, 2 and 5 are conventionally reserved for other tools.
    for slot in (3, 4):
        try:
            monitor.use_tool_id(slot, "TraceDiff")
            break
        except ValueError:
            continue
    else:
        raise TraceError(
            "MONITORING_BUSY", "No free monitoring slot for --hits. Use --lines instead."
        )

    owner = threading.get_ident()
    active = {}

    def on_line(code, line):
        # Monitoring events are interpreter-wide. A worker must not consume
        # the main thread's first observation of this bytecode location.
        if threading.get_ident() == owner:
            if line > 0:
                active[id(code)][1].add(line)
            return monitor.DISABLE

    def observe(code, step):
        # Code objects in different files can compare equal. Keep each
        # instrumented object until cleanup rather than keying by equality.
        if id(code) not in active:
            if step.hit_lines is None:
                step.hit_lines = set()
            active[id(code)] = (code, step.hit_lines)
            monitor.set_local_events(slot, code, monitor.events.LINE)

    def clear_lines():
        for code, _ in active.values():
            monitor.set_local_events(slot, code, 0)

    # Closing an ExitStack twice is safe. If the worker uses the freed slot
    # for its own tool, unwinding this context must leave that new tool alone.
    with ExitStack() as cleanup:
        cleanup.callback(monitor.free_tool_id, slot)
        try:
            monitor.register_callback(slot, monitor.events.LINE, on_line)
        except (RuntimeError, ValueError) as exc:
            raise TraceError(
                "HITS_UNAVAILABLE", "Cannot register the line monitor. Use --lines instead."
            ) from exc
        cleanup.callback(monitor.register_callback, slot, monitor.events.LINE, None)
        cleanup.callback(clear_lines)
        cleanup.callback(_monitors.discard, cleanup)
        _monitors.add(cleanup)
        yield observe
