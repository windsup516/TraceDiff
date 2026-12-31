"""Strict JSONL: one complete run per file, one final run_end, no silent overwrites."""

from __future__ import annotations

import io
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..engine.validation import MAX_NODES, TraceError, validate_run

MAX_BYTES = 32 * 1024 * 1024
# Never a possible JSON value, including explicit null. Consumed only by the
# external I/O adapters before validation or writing a TraceDiff record.
UNSAFE_NUMBER = object()


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k] = v
    return result


def _bad_constant(_):
    raise ValueError("invalid number")


def _portable_float(raw):
    """Do not silently turn 1e-401 into 0.0 or high-precision prices into 0.1."""
    value = float(raw)
    try:
        if abs(value) <= 2**53 - 1 and Decimal(raw) == Decimal(str(value)):
            return value
    except InvalidOperation:
        # An extreme exponent may exceed Decimal's own representation.
        pass
    return UNSAFE_NUMBER


def _portable_int(raw):
    # Avoid converting huge digit strings or losing the other fields in a step.
    if len(raw.lstrip("-")) <= 16:
        value = int(raw)
        if abs(value) <= 2**53 - 1:
            return value
    return UNSAFE_NUMBER


def parse_value(raw: bytes, *, portable=False):
    """One JSON value, with the same duplicate-key policy as a trace record."""
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique,
        parse_constant=_bad_constant,
        parse_float=_portable_float if portable else None,
        parse_int=_portable_int if portable else None,
    )


def parse_record(raw: bytes, line: int, *, portable=False) -> dict:
    try:
        row = parse_value(raw, portable=portable)
        if not isinstance(row, dict):
            raise ValueError
    except (ValueError, RecursionError) as exc:
        where = f"line {line}" if line > 0 else "the final line"
        raise TraceError("INVALID_JSONL", f"Invalid JSONL at {where}") from exc
    return row


def _read(stream):
    rows = []
    footer = None
    size = 0
    while True:
        line = stream.readline(MAX_BYTES + 1)
        if not line:
            break
        size += len(line)
        if size > MAX_BYTES:
            raise TraceError("RUN_TOO_LARGE")
        if footer is not None:
            raise TraceError("TRAILING_RECORD")
        row = parse_record(line, len(rows) + 1)
        if row.get("type") == "run_end":
            footer = row
        else:
            rows.append(row)
            if len(rows) > MAX_NODES:
                raise TraceError("INVALID_NODE_COUNT")
    run = {"nodes": rows, "meta": footer}
    validate_run(run)
    return run


def loads_run(text: str) -> dict:
    return _read(io.BytesIO(text.encode()))


def load_run(path: str | Path) -> dict:
    try:
        with Path(path).open("rb") as stream:
            return _read(stream)
    except OSError as exc:
        raise TraceError("READ_FAILED", "Could not read trace file") from exc
