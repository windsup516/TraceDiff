"""Deterministic, offline traces: no real API requests, clocks or user content."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path

from ..engine import validate_run

_NAMES = {
    "request": ("接收请求", "Receive request"),
    "gateway": ("限流与熔断", "Rate limiter"),
    "router": ("路由分发", "Route request"),
    "model": ("模型推理", "Model inference"),
    "format": ("格式化输出", "Format response"),
    "fallback": ("降级响应", "Fallback"),
}
_PROMPT = "Explain vector search in one sentence."
_ANSWER = "Vector search uses embedding similarity."


def _make(version, rid, stamp, title, *, failed=False, jitter=0):
    identity = {"schema_version": 1, "version": version, "run_id": rid, "case_id": "chat-normal"}
    rows = []
    elapsed = 0

    def add(key, ms, inputs, output, error=None):
        nonlocal elapsed
        cn, en = _NAMES[key]
        rows.append(
            {
                **identity,
                "type": "node",
                "node_id": key,
                "name": cn,
                "parent_id": rows[-1]["node_id"] if rows else None,
                "depends_on": [],
                "input": inputs,
                "output": output,
                "start_us": elapsed * 1000,
                "latency_ms": ms,
                "status": "error" if error else "ok",
                "error": error,
                "tags": {"name_en": en},
            }
        )
        elapsed += ms

    request = {"model": "auto", "prompt": _PROMPT}
    add("request", 5, {"method": "POST", "path": "/chat", "body": request}, request)
    if version == "v2":
        err = {
            "type": "RateLimitError",
            "message": "429 Too Many Requests",
            "stack": 'Traceback (most recent call last):\n  File "pipeline.py", line 18, in chat\n    gateway.check(request)\n  File "gateway.py", line 42, in check\n    raise RateLimitError("429 Too Many Requests")\nRateLimitError: 429 Too Many Requests',
        }
        add(
            "gateway",
            3 if failed else 12,
            {"rpm": 120 if failed else 81, "limit": 100},
            None if failed else {"allowed": True, "remaining": 19},
            err if failed else None,
        )
    if failed:
        answer = "Please retry in 30 seconds."
        add("fallback", 9, {"status": 429, "strategy": "retry-later"}, {"answer": answer})
    else:
        plan = {"profile": "balanced", "temperature": 0.2, "max_tokens": 128}
        add("router", (20 if version == "v1" else 32) + jitter, request, plan)
        answer = _ANSWER
        result = {
            "answer": answer,
            "model": "model-small" if version == "v1" else "model-large",
            "provider": "provider-a" if version == "v1" else "provider-b",
        }
        add("model", 170 + 2 * jitter, {**plan, "prompt": _PROMPT}, result)
    add("format", 5, {"answer": answer}, {"role": "assistant", "content": answer})
    run = {
        "nodes": rows,
        "meta": {
            **identity,
            "type": "run_end",
            "started_at": stamp,
            "duration_ms": elapsed,
            "node_count": len(rows),
            "status": "ok",
            "label": title,
        },
    }
    validate_run(run)
    return run


def scenarios():
    return [
        _make("v1", "demo-v1", "2026-05-16T10:00:00Z", "Baseline"),
        _make("v2", "demo-v2", "2026-05-16T10:05:00Z", "Gateway"),
        _make("v2", "demo-429", "2026-05-16T08:00:00Z", "429 fallback", failed=True),
    ]


def samples():
    """A short reproducible history for the Trends view. These are explicitly synthetic."""
    from ..storage.reader import loads_run

    runs = scenarios()
    folder = files("tracediff.demo").joinpath("compute")
    for version in ("v1", "v2"):
        runs.append(
            loads_run(folder.joinpath(f"energy-{version}.jsonl").read_text(encoding="utf8"))
        )
    for version in ("v1", "v2"):
        for i, jitter in enumerate(
            (1, -1, 2, 0, -2, 1, 1, -1, 0, -2, 2, 1, -1, 0, -2, 0, 1, -1, 0)
        ):
            runs.append(
                _make(
                    version,
                    f"sample-{version}-{i + 1:02}",
                    f"2026-05-16T09:{i:02}:00Z",
                    f"Sample {i + 1:02}",
                    jitter=jitter,
                )
            )
    return runs


def dump_run(run: dict) -> str:
    return "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        for row in [*run["nodes"], run["meta"]]
    )


def write_demo(directory):
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    for run in scenarios():
        path = root / (run["meta"]["run_id"] + ".jsonl")
        with path.open("x", encoding="utf-8", newline="\n") as out:
            out.write(dump_run(run))
