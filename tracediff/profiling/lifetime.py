"""Prevent automatic input collection from extending argument lifetimes."""

import dis
import inspect
import sys
from types import CodeType

# 3.10 synchronizes locals at each trace event. On 3.11/12 only an explicit
# read creates the stale mapping. 3.13+ exposes a write-through proxy instead.
SYNC_LOCALS = sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 10)
CACHED_LOCALS = sys.implementation.name == "cpython" and (3, 11) <= sys.version_info[:2] < (3, 13)


SUSPENDABLE = inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR | inspect.CO_COROUTINE


def argument_names(code):
    n = (
        code.co_argcount
        + code.co_kwonlyargcount
        + bool(code.co_flags & inspect.CO_VARARGS)
        + bool(code.co_flags & inspect.CO_VARKEYWORDS)
    )
    return code.co_varnames[:n]


def _instructions(code):
    data = code.co_code
    arg = 0
    for pos in range(0, len(data), 2):
        op = data[pos]
        arg = (arg << 8) | data[pos + 1]
        if op == dis.EXTENDED_ARG:
            continue
        yield pos, op, arg
        arg = 0


def _writes(code, names):
    """Decode only CPython 3.10–3.12 wordcode stores. Never repr a LOAD_CONST."""
    varnames = code.co_varnames
    if SYNC_LOCALS:
        cells = code.co_cellvars + code.co_freevars
    else:
        # From 3.11 a cell argument shares its existing local slot.
        local_names = set(varnames)
        extra = tuple(k for k in code.co_cellvars if k not in local_names)
        cells = varnames + extra + code.co_freevars
    for pos, op, arg in _instructions(code):
        name = None
        if op in (dis.opmap["STORE_FAST"], dis.opmap["DELETE_FAST"]):
            name = varnames[arg]
        elif op in (dis.opmap["STORE_DEREF"], dis.opmap["DELETE_DEREF"]):
            name = cells[arg]
        if name in names:
            yield pos, name


def _child_writes(code, names):
    for child in code.co_consts:
        if type(child) is CodeType:
            shared = names.intersection(child.co_freevars)
            if shared and (any(_writes(child, shared)) or _child_writes(child, shared)):
                return True
    return False


def closure_hints(code):
    """Resolve sibling writes against lexical bindings, not bare variable names.

    Only needed for pre-3.13 CPython files with a nonlocal or assignment
    expression. Inspect compiler output, never execute a project module.
    """
    readers = {}
    writes = set()
    suspended = set()

    def visit(block, outer):
        cells = {name: outer[name] for name in block.co_freevars if name in outer}
        if cells:
            readers[(block.co_filename, block.co_name, block.co_firstlineno)] = cells
            writes.update(cells[name] for _, name in _writes(block, cells))
        if block.co_cellvars:
            owned = {name: (id(block), name) for name in block.co_cellvars}
            if block.co_flags & SUSPENDABLE:
                suspended.update(owned[name] for name in argument_names(block) if name in owned)
            cells = {**cells, **owned}
        for child in block.co_consts:
            if type(child) is CodeType:
                visit(child, cells)

    visit(code, {})
    hints = {
        key: {name for name, binding in cells.items() if binding in writes}
        for key, cells in readers.items()
    }
    return hints, not suspended.isdisjoint(writes)


class _Sync:
    """CPython 3.10: refresh only around writes, including same-line uses."""

    def __init__(self, code, offsets):
        self.last = max(offsets)
        self.lines = {}
        self.nonlocal_updates = {
            pos + 2: name for pos, name in offsets.items() if name in code.co_freevars
        }
        # Keep line events through loops that can revisit a store. 3.10
        # absolute jumps count instructions, f_lasti counts bytes.
        for pos, op, arg in _instructions(code):
            if op in dis.hasjabs and arg * 2 <= self.last < pos:
                self.last = pos
        for start, end, line in code.co_lines():
            for pos in range(start, end, 2):
                if pos in offsets:
                    self.lines[line] = pos

    def refresh(self, frame, stack):
        name = self.nonlocal_updates.get(frame.f_lasti)
        if name is None:
            return
        # An active sibling closure has a separate synchronized dictionary.
        # A read refreshes the stale free variable without writing to locals.
        for parent in reversed(stack[:-1]):
            other = parent["frame"]
            if name in other.f_code.co_freevars or name in other.f_code.co_cellvars:
                _ = other.f_locals


class _Plan:
    def __init__(self, writes, nested):
        self.writes = writes
        self.nested = nested
        self.skip = bool(writes or nested)
        self._sync = None

    def sync(self, frame, notices):
        # CPython 3.10 already synchronized these values on entering the
        # callback, even without --io. Inspect types only, never edit locals.
        code = frame.f_code
        if self.nested and code.co_flags & SUSPENDABLE and code.co_cellvars:
            # Dynamic code might not have been visible during preflight.
            notices.add("LIFETIME_UNCERTAIN")
        if not self.writes:
            return None
        values = frame.f_locals
        for name in self.writes.values():
            kind = type(values.get(name))
            if not any(kind is t for t in (int, float, bool, str, bytes, complex, type(None))):
                if self._sync is None:
                    self._sync = _Sync(code, self.writes)
                return self._sync
        return None


def lifetime_plan(code, nonlocals=()):
    names = set(argument_names(code)).union(code.co_freevars)
    if not names:
        return _Plan({}, False)
    try:
        shared = not set(code.co_freevars).isdisjoint(nonlocals)
        return _Plan(dict(_writes(code, names)), shared or _child_writes(code, names))
    except (IndexError, RecursionError, TypeError, ValueError):
        # Unknown code layout: don't assume that reading arguments is harmless.
        return _Plan({}, True)
