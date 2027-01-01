import json

import pytest

from tracediff import TraceError, compare, load_run
from tracediff.demo import scenarios, write_demo
from tracediff.storage.repository import Catalog


def test_main_demo(tmp_path):
    write_demo(tmp_path)
    store = Catalog(tmp_path)
    public = store.listing()
    assert (public["base"], public["target"]) == ("demo-v1", "demo-v2")
    d = compare(store.get("demo-v1"), store.get("demo-v2"))
    s = d["summary"]
    assert [s[k] for k in ("total_base_ms", "total_target_ms", "delta_ms", "delta_pct")] == [
        200,
        224,
        24,
        12,
    ]
    assert [s[k] for k in ("unchanged", "changed", "added", "removed", "error")] == [2, 2, 1, 0, 0]
    assert [
        s[k] for k in ("output_drifts", "latency_regressions", "edges_added", "edges_removed")
    ] == [1, 1, 2, 1]
    assert {n["node_id"]: n["reasons"] for n in d["nodes"] if n["reasons"]} == {
        "gateway": ["node_added"],
        "router": ["parents_changed", "latency_regressed"],
        "model": ["output_changed"],
    }


def test_429_demo():
    s = Catalog.demo()
    d = compare(s.get("demo-v1"), s.get("demo-429"))
    assert [d["summary"][k] for k in ("unchanged", "changed", "added", "removed", "error")] == [
        1,
        1,
        1,
        2,
        1,
    ]
    err = next(n for n in d["nodes"] if n["status"] == "error")
    assert "429" in err["target"]["error"]["stack"]
    assert d["target_run"]["status"] == "ok"


def test_cross_language_checkout_opens_without_toolchains():
    from tracediff.report import gate

    store = Catalog.demo()
    result = compare(store.get("cart-node"), store.get("cart-go"))
    assert result["timing_check"]["status"] == "unverified"
    assert result["summary"]["output_drifts"] == 2
    assert result["diagnostics"]["same_input_drift"] == ["shipping"]
    assert result["diagnostics"]["upstream_drift"] == [
        {"node_id": "invoice", "parents": ["shipping"]}
    ]
    assert gate(result, "error,output,skipped")["failed"] == ["output"]
    nodes = {n["node_id"]: n for n in result["nodes"]}
    assert nodes["shipping"]["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/fee_cents", "before": 0, "after": 600}
    ]
    assert nodes["invoice"]["target"]["output"] == {"total_cents": 10600}
    assert not nodes["process"]["io_diff"]["comparable"]


def test_fixtures_do_not_drift():
    from pathlib import Path

    files = (Path(__file__).resolve().parents[2] / "tracediff/demo/fixtures").glob("*.jsonl")
    assert sorted((load_run(p) for p in files), key=lambda r: r["meta"]["run_id"]) == sorted(
        scenarios(), key=lambda r: r["meta"]["run_id"]
    )


def test_corrupt_and_duplicate_files_do_not_override(tmp_path):
    write_demo(tmp_path)
    original = next(tmp_path.glob("*.jsonl"))
    rid = load_run(original)["meta"]["run_id"]
    (tmp_path / "duplicate.jsonl").write_bytes(original.read_bytes())
    (tmp_path / "bad.jsonl").write_text("{no")
    (tmp_path / "ignored.tmp").write_text("waiting")
    catalog = Catalog(tmp_path)
    issues = catalog.listing()["issues"]
    assert {issue["code"] for issue in issues} == {"INVALID_JSONL", "DUPLICATE_RUN_ID"}
    with pytest.raises(TraceError) as exc:
        catalog.get(rid)
    assert exc.value.code == "DUPLICATE_RUN_ID"


def test_catalog_keeps_indexed_files_across_chdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TRACEDIFF_DIR", "records")
    write_demo("records")
    catalog = Catalog()
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    assert catalog.get("demo-v1") == scenarios()[0]
    cohort = catalog.cohort("v2", "chat-normal", 5)
    assert [r["meta"]["run_id"] for r in cohort] == ["demo-v2", "demo-429"]


def test_bad_jsonl_line(tmp_path):
    original = scenarios()[0]
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{}\n" + json.dumps(original["meta"]) + "\n{}\n")
    with pytest.raises(TraceError) as exc:
        load_run(bad)
    assert exc.value.code == "TRAILING_RECORD"


def test_catalog_case_match_first(tmp_path, run):
    for i, (version, case) in enumerate([("a", "same"), ("a", "other"), ("b", "same")]):
        data = run(
            version=version, case_id=case, run_id=str(i), started_at=f"2026-01-01T00:00:0{i}Z"
        )
        (tmp_path / f"{i}.jsonl").write_text(json.dumps(data["meta"]) + "\n")
    listing = Catalog(tmp_path).listing()
    assert (listing["base"], listing["target"]) == ("0", "2")
