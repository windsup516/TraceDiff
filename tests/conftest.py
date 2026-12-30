"""Factories for the public, JSON-compatible TraceDiff v1 contract."""

import pytest


@pytest.fixture
def node():
    def make(node_id="router", parent_id="request", **extra):
        return {
            "schema_version": 1,
            "type": "node",
            "run_id": "run_a",
            "version": "v1",
            "case_id": "chat",
            "node_id": node_id,
            "name": node_id.title(),
            "parent_id": parent_id,
            "depends_on": [],
            "input": {"query": "hello"},
            "output": {"model": "A"},
            "start_us": 0,
            "latency_ms": 100,
            "status": "ok",
            "error": None,
            **extra,
        }

    return make


@pytest.fixture
def run():
    def make(*nodes, **extra):
        meta = {
            "type": "run_end",
            "schema_version": 1,
            "run_id": "run_a",
            "version": "v1",
            "case_id": "chat",
            "started_at": "2026-12-30T10:00:00.000Z",
            "node_count": len(nodes),
            "status": "ok",
            "duration_ms": 250,
            **extra,
        }
        common = {k: meta[k] for k in ("run_id", "version", "case_id")}
        return {"meta": meta, "nodes": [{**n, **common} for n in nodes]}

    return make


@pytest.fixture
def pair(node, run):
    def make(left=None, right=None, *, base=True, target=True, **config):
        from tracediff.engine import compare

        root = node("request", None)
        a = run(root, *([node(**(left or {}))] if base else []))
        b = run(
            root,
            *([node(**(right or {}))] if target else []),
            version="v2",
            run_id="run_b",
        )
        return next(
            n for n in compare(a, b, **config)["nodes"] if n["node_id"] == "router"
        )

    return make
