"""Read a small catalog of immutable files. No database or background index process."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..engine import TraceError
from ..engine.measurement import measurement
from ..engine.validation import validate_meta
from .reader import MAX_BYTES, load_run, parse_record
from .writer import trace_dir


def _time(row):
    return (
        datetime.fromisoformat(row["started_at"].replace("Z", "+00:00")).timestamp(),
        row["run_id"],
    )


def _footer(path):
    """Index the bounded final line only; selected runs get a full validation pass."""
    with path.open("rb") as fp:
        length = fp.seek(0, 2)
        if length > MAX_BYTES:
            raise TraceError("RUN_TOO_LARGE")
        start = max(0, length - 65536)
        fp.seek(start)
        lines = fp.read().splitlines()
        if start and len(lines) < 2:
            raise TraceError("FOOTER_TOO_LARGE")
        if not lines:
            raise TraceError("INCOMPLETE_RUN")
    row = parse_record(lines[-1], -1)
    if row.get("type") != "run_end":
        raise TraceError("INCOMPLETE_RUN")
    validate_meta(row)
    return row


class Catalog:
    """A point-in-time catalog. A duplicate ID never silently selects a winner."""

    def __init__(self, directory=None, *, synthetic=None):
        self.entries = {}
        self.duplicates = set()
        self.issues = []
        self.synthetic = synthetic is not None
        if self.synthetic:
            for run in synthetic:
                self._add(run["meta"], run)
        else:
            root = trace_dir(directory)
            if root.exists() and not root.is_dir():
                raise TraceError("INVALID_DIRECTORY")
            for filename in sorted([*root.glob("*.jsonl"), *root.glob("*/*.jsonl")]):
                if filename.is_symlink() or filename.parent.is_symlink() or not filename.is_file():
                    continue
                try:
                    self._add(_footer(filename), filename)
                except (OSError, TraceError) as exc:
                    self.issues.append(
                        {"file": filename.name, "code": getattr(exc, "code", "READ_FAILED")}
                    )
        self.rows = sorted((m for m, _ in self.entries.values()), key=_time, reverse=True)

    @classmethod
    def demo(cls):
        from ..demo import samples

        return cls(synthetic=samples())

    @classmethod
    def pair(cls, base, target):
        """Two explicit runs; caller order wins even when clocks disagree."""
        store = cls(synthetic=[base, target])
        store.synthetic = False
        store.rows = [target["meta"], base["meta"]]
        return store

    def _add(self, meta, value):
        key = meta["run_id"]
        if key in self.entries or key in self.duplicates:
            self.duplicates.add(key)
            self.entries.pop(key, None)
            self.issues.append({"code": "DUPLICATE_RUN_ID", "id": key})
        else:
            self.entries[key] = (meta, value)

    def listing(self):
        target = self.rows[0] if self.rows else None
        peers = [m for m in self.rows[1:] if m["case_id"] == target["case_id"]]
        others = [m for m in peers if m["version"] != target["version"]]
        base = next(iter(others or peers or self.rows[1:]), None)
        return {
            "runs": self.rows,
            "issues": self.issues,
            "demo": self.synthetic,
            "base": base and base["run_id"],
            "target": target and target["run_id"],
        }

    def get(self, rid):
        if rid in self.duplicates:
            raise TraceError("DUPLICATE_RUN_ID")
        if rid not in self.entries:
            raise TraceError("RUN_NOT_FOUND")
        meta, value = self.entries[rid]
        if not isinstance(value, Path):
            return value
        if value.is_symlink() or value.parent.is_symlink():
            raise TraceError("READ_FAILED")
        run = load_run(value)
        if run["meta"] != meta:
            raise TraceError("RUN_CHANGED")
        return run

    def cohort(self, version, case_id, limit):
        # A cohort is a statistical claim. Never silently omit an invalid,
        # duplicate or incomplete file and then compute a clean-looking P50/P95.
        if self.issues:
            raise TraceError(
                "CATALOG_ISSUES", "Fix invalid or duplicate traces before running trends"
            )
        if not 1 <= limit <= 200:
            raise TraceError("INVALID_LIMIT")
        matching = [
            m["run_id"] for m in self.rows if m["version"] == version and m["case_id"] == case_id
        ]
        # Never retain hundreds of raw request/response bodies to compute percentiles.
        runs = []
        for rid in matching[:limit]:
            run = self.get(rid)
            compact = [
                {
                    **{
                        k: v
                        for k, v in n.items()
                        if k not in ("source_index", "source_format", "profile", "capture_gaps")
                    },
                    "input": None,
                    "output": None,
                    "tags": {},
                    "error": None
                    if not n["error"]
                    else {"type": "error", "message": "", "stack": ""},
                }
                for n in run["nodes"]
            ]
            meta = run["meta"]
            # Save mode evidence from older profiles before discarding them.
            if "measurement" not in meta and (mode := measurement(run)):
                meta = {**meta, "measurement": mode}
            runs.append({"meta": meta, "nodes": compact})
        return runs
