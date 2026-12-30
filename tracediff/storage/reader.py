"""Strict JSONL: one complete run per file, one final run_end, no silent overwrites."""

from __future__ import annotations

import io
import json
from pathlib import Path

from ..engine.validation import MAX_NODES, TraceError, validate_run

MAX_BYTES = 32 * 1024 * 1024


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k] = v
    return result


def _bad_constant(_):
    raise ValueError("invalid number")


def parse_record(raw: bytes, line: int) -> dict:
    try:
        row = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_bad_constant
        )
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
