"""Report failures without invoking application formatting, properties or source loaders."""

from __future__ import annotations

import builtins
import traceback
from collections import deque

# Read the native descriptors directly, even if an exception class or its
# metaclass defines its own attributes with these names.
_type_name = type.__dict__["__name__"].__get__
_type_mro = type.__dict__["__mro__"].__get__
exception_traceback = BaseException.__traceback__.__get__


def is_subclass_type(kind, base):
    try:
        return any(item is base for item in _type_mro(kind))
    except Exception:
        return False


def is_exception_kind(exc, *bases):
    return any(is_subclass_type(type(exc), base) for base in bases)


def _message(exc, name, snapshot):
    # A subclass may deliberately hide its raw arguments. Even built-ins such
    # as OSError can have arbitrary objects in extra fields (e.g. filename).
    # Format only plain scalar args, not the instance's custom fields.
    if vars(builtins).get(name) is not type(exc):
        return "[omitted]"
    args = BaseException.args.__get__(exc)
    if len(args) > 16:
        return "[omitted]"
    for arg in args:
        kind = type(arg)
        if arg is not None and kind is not str and kind is not bool and kind is not float:
            if kind is not int or arg.bit_length() > 1024:
                return "[omitted]"
    # KeyError and multiple args use repr escaping. Mask the plain
    # strings before formatting or a newline/backslash can defeat matching.
    clean = tuple(snapshot.text(item) if type(item) is str else item for item in args)
    if not clean:
        return ""
    if len(clean) > 1:
        return str(clean)
    return repr(clean[0]) if type(exc) is KeyError else str(clean[0])


def error_details(exc, snapshot, *, location=None, stack_limit=None, tb=None):
    """Return metadata only when no complete redaction filter is available."""
    name = _type_name(type(exc))
    message = stack = "[omitted]"
    if (
        snapshot is not None
        and snapshot.mode == "full"
        and not snapshot.redactions.overflow
        and not snapshot.redactions.omit_error_text
    ):
        limit = stack_limit or snapshot.max_chars
        message = _message(exc, name, snapshot)
        frames = deque(maxlen=256)
        # CPython 3.10/3.11 can supply the traceback before attaching it
        # to the exception itself. Never keep references to a handled error.
        for frame, line in traceback.walk_tb(tb if tb is not None else exception_traceback(exc)):
            if location is None:
                filename, function = frame.f_code.co_filename, frame.f_code.co_name
            else:
                match = location(frame.f_code)
                if match is None:
                    continue
                filename, function = match
            if len(frames) == frames.maxlen:
                snapshot.warnings.add("TRUNCATED")
            frames.append(f'  File "{filename}", line {line}, in {function}')
        tail = f"{name}: {message}"
        stack = snapshot.text(
            "\n".join(["Traceback (most recent call last):", *frames, tail]) if frames else tail
        )
        if len(message) > snapshot.max_chars or len(stack) > limit:
            snapshot.warnings.add("TRUNCATED")
            message = message[: snapshot.max_chars]
            stack = stack[-limit:]
    return {"type": name, "message": message, "stack": stack}
