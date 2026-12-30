"""A thread-safe, atomic publisher for local JSONL runs."""

from __future__ import annotations

import json
import os
import platform
import re
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter_ns

from ..engine.validation import MAX_NODES, TraceError, validate_node, validate_run
from .reader import MAX_BYTES


def trace_dir(directory=None) -> Path:
    return Path(
        directory if directory is not None else os.getenv("TRACEDIFF_DIR", ".tracediff/traces")
    ).expanduser()


def _folder(version: str) -> str:
    # Version is a label, not a path. Non-portable branch names share a safe directory.
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", version) and not version.endswith("."):
        return version
    return "_versions"


class RunWriter:
    def __init__(self, version: str, case_id: str, directory=None, *, collector, io, lines=False):
        # Snapshot before the workload can change process state. Never record a
        # hostname, executable, working directory, environment, or command line.
        self.measurement = {
            "collector": collector,
            "lines": lines,
            "io": io,
            "python": ".".join(map(str, sys.version_info[:3])),
            "implementation": sys.implementation.name,
            "platform": sys.platform,
            "machine": re.sub(r"[^A-Za-z0-9_.-]", "_", platform.machine() or "unknown")[:64],
        }
        self.run_id = uuid.uuid4().hex
        self.identity = {
            "schema_version": 1,
            "run_id": self.run_id,
            "version": version,
            "case_id": case_id,
        }
        self.path = trace_dir(directory) / _folder(version) / (self.run_id + ".jsonl")
        self.tmp = self.path.with_suffix(".tmp")
        self.lock = threading.RLock()
        self.stream = None
        self.skeleton = []
        self.started_at = (
            datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        )
        self.start_ns = perf_counter_ns()

    def start(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.parent.is_symlink():
            raise TraceError("INVALID_DIRECTORY")
        self.stream = open(self.tmp, "xb", opener=lambda path, flags: os.open(path, flags, 0o600))
        self.start_ns = perf_counter_ns()

    def _write(self, record):
        data = (
            json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        ).encode()
        if self.stream is None or self.stream.closed:
            raise TraceError("RUN_CLOSED")
        if self.stream.tell() + len(data) > MAX_BYTES:
            raise TraceError("RUN_TOO_LARGE")
        self.stream.write(data)
        self.stream.flush()

    def append(self, record):
        with self.lock:
            if len(self.skeleton) >= MAX_NODES:
                raise TraceError("INVALID_NODE_COUNT")
            validate_node(record)
            self._write(record)
            # Topology validation at commit needs identities and edges, not retained I/O.
            self.skeleton.append(
                {
                    **{
                        k: v
                        for k, v in record.items()
                        if k not in ("source_index", "profile", "capture_gaps")
                    },
                    "tags": {},
                    "input": None,
                    "output": None,
                    "status": "ok",
                    "error": None,
                }
            )

    def finish(self, status, *, duration_ms=None):
        duration = (
            duration_ms
            if duration_ms is not None
            else (perf_counter_ns() - self.start_ns) // 1000 / 1000
        )
        with self.lock:
            meta = {
                **self.identity,
                "type": "run_end",
                "node_count": len(self.skeleton),
                "duration_ms": duration,
                "measurement": self.measurement,
                "status": status,
                "started_at": self.started_at,
            }
            validate_run({"nodes": self.skeleton, "meta": meta})
            self._write(meta)
            self.stream.close()
            os.replace(self.tmp, self.path)

    def abort(self):
        with self.lock:
            if self.stream is not None:
                try:
                    self.stream.close()
                finally:
                    self.tmp.unlink(missing_ok=True)
