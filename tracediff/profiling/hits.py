"""Per-run monitoring: line presence and nested exception propagation."""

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


class ExecutionMonitor(ExitStack):
    """Share one optional monitoring slot, including when --hits is enabled."""

    slot = None
    reraises = None

    def _reserve(self, monitor):
        if self.slot is not None:
            return self.slot
        # 0, 1, 2 and 5 are conventionally reserved for other tools.
        for slot in (3, 4):
            try:
                monitor.use_tool_id(slot, "TraceDiff")
            except ValueError:
                continue
            self.slot = slot
            # ExitStack can be closed twice: a forked worker can reuse the
            # freed slot without the inherited context freeing it again.
            self.callback(monitor.free_tool_id, slot)
            self.callback(_monitors.discard, self)
            _monitors.add(self)
            return slot
        return None

    def watch_reraises(self, callback):
        """RERAISE is interpreter-wide, not a local event. Arm it only on demand."""
        if self.reraises is not None:
            return self.reraises
        self.reraises = False
        monitor = getattr(sys, "monitoring", None)
        if monitor is None or not hasattr(monitor.events, "RERAISE"):
            return False
        slot = self._reserve(monitor)
        if slot is None:
            return False
        event = monitor.events.RERAISE
        try:
            monitor.register_callback(slot, event, callback)
            self.callback(monitor.register_callback, slot, event, None)
            monitor.set_events(slot, event)
        except (RuntimeError, ValueError):
            return False
        self.callback(monitor.set_events, slot, 0)
        self.reraises = True
        return True

    def line_hits(self):
        monitor = require_monitoring()
        slot = self._reserve(monitor)
        if slot is None:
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

        try:
            monitor.register_callback(slot, monitor.events.LINE, on_line)
        except (RuntimeError, ValueError) as exc:
            raise TraceError(
                "HITS_UNAVAILABLE", "Cannot register the line monitor. Use --lines instead."
            ) from exc
        self.callback(monitor.register_callback, slot, monitor.events.LINE, None)
        self.callback(clear_lines)
        return observe


@contextmanager
def line_hits():
    """Backward-compatible one-shot wrapper for internal integrations."""
    with ExecutionMonitor() as monitor:
        yield monitor.line_hits()
