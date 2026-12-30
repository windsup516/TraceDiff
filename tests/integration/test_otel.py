"""Language-neutral, local OTLP/JSON support. No collectors or exporters needed."""

import json
from pathlib import Path

import pytest

from tracediff import TraceError, compare
from tracediff.cli import main


def span(i, name, start, end, *, parent=None, error=False, attributes=None):
    row = {
        "traceId": "1" * 32,
        "spanId": f"{i:016x}",
        "name": name,
        "startTimeUnixNano": str(1700000000000000000 + start),
        "endTimeUnixNano": str(1700000000000000000 + end),
        "attributes": [
            {"key": k, "value": {"stringValue": v}} for k, v in (attributes or {}).items()
        ],
        "status": {"code": 2 if error else 1, "message": "unused status detail"},
    }
    if parent:
        row["parentSpanId"] = f"{parent:016x}"
    return row


def export(*steps):
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "math"}}]
                },
                "scopeSpans": [{"scope": {"name": "example"}, "spans": list(steps)}],
            }
        ]
    }


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf8")
    return path


def parse(path, *, io=False):
    from tracediff.otel import read_otel

    return read_otel(path, "base", "calculation", with_io=io)


def test_out_of_order_otlp_with_integer_precision_and_no_private_attributes(tmp_path):
    data = export(
        span(
            2,
            "solve",
            800,
            1200850,
            parent=1,
            attributes={"private": "secret value", "tracediff.input": "user data"},
        ),
        span(1, "request", 0, 2000456),
    )
    run = parse(write(tmp_path / "a.json", data))
    assert run["meta"]["duration_ms"] == 2
    assert run["meta"]["started_at"] == "2023-11-14T22:13:20.000000Z"
    child = next(n for n in run["nodes"] if n["name"] == "solve")
    assert child["latency_ms"] == 1.2 and child["start_us"] == 1
    assert child["parent_id"] == "math::request"
    assert "METADATA_ONLY" in child["capture_warnings"]
    for private in ("secret value", "user data", "unused status detail", "1" * 32):
        assert private not in json.dumps(run)


def test_explicit_identity_survives_renaming_and_changed_parent(tmp_path):
    def attr(value):
        return {
            "tracediff.node_id": "solve",
            "tracediff.input": '{"n":2}',
            "tracediff.output": json.dumps({"answer": value}),
        }

    a = export(
        span(1, "job", 0, 4000000), span(2, "a", 4000, 1504000, parent=1, attributes=attr(4))
    )
    b = export(
        span(1, "job", 0, 5000000),
        span(2, "b", 4000, 2804000, parent=3, attributes=attr(5)),
        span(3, "branch", 0, 3000000, parent=1),
    )
    before = parse(write(tmp_path / "a.json", a), io=True)
    after = parse(write(tmp_path / "b.json", b), io=True)
    result = compare(before, after)
    item = next(n for n in result["nodes"] if n["node_id"] == "solve")
    assert item["reasons"] == ["renamed", "parents_changed", "output_changed", "latency_regressed"]
    assert item["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/answer", "before": 4, "after": 5}
    ]
    assert result["summary"]["added"] == 1


def test_repeated_names_signaled_and_error_stays_visible(tmp_path):
    data = export(span(1, "step", 0, 5000), span(2, "step", 1000, 5000, parent=1, error=True))
    run = parse(write(tmp_path / "trace.json", data))
    assert len(set(n["node_id"] for n in run["nodes"])) == 2
    assert all("POSITIONAL_ID" in n["capture_warnings"] for n in run["nodes"])
    assert run["nodes"][1]["error"]["type"] == "SpanError"
    assert run["nodes"][1]["error"]["message"] == "[omitted]"
    assert run["meta"]["status"] == "ok"


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "format",
        "duration",
        "missing",
        "mixed",
        "duplicate",
        "cycle",
        "unsafe",
        "duplicate_id",
        "bad_time",
        "tags",
        "missing_id",
    ],
)
def test_reject_incomplete_and_ambiguous_exports(tmp_path, case):
    a = span(1, "parent", 0, 10)
    b = span(2, "child", 0, 10, parent=1)
    data = export(a, b)
    if case == "empty":
        data = export()
    if case == "format":
        data = {"unknown": "wrong"}
    if case == "duration":
        b["endTimeUnixNano"] = "0"
    if case == "missing":
        b["parentSpanId"] = "a" * 16
    if case == "mixed":
        b["traceId"] = "b" * 32
    if case == "duplicate":
        b["spanId"] = a["spanId"]
    if case == "cycle":
        a["parentSpanId"] = b["spanId"]
    if case == "unsafe":
        a["status"]["code"] = 7
    if case == "duplicate_id":
        a["attributes"] = b["attributes"] = [
            {"key": "tracediff.node_id", "value": {"stringValue": "same"}}
        ]
    if case == "bad_time":
        a["endTimeUnixNano"] = "1.3"
    if case == "tags":
        a["attributes"] = "incorrect"
    if case == "missing_id":
        del b["spanId"]
    with pytest.raises(TraceError):
        parse(write(tmp_path / "a.json", data))


def test_otel_cli_in_memory_and_ci(tmp_path, monkeypatch, capsys):
    from tracediff import server

    a = write(tmp_path / "a.json", export(span(1, "math", 0, 4000000)))
    b = write(tmp_path / "b.json", export(span(1, "math", 0, 6000000)))
    args = ["otel", str(a), str(b)]
    assert main([*args, "--format", "json", "--fail-on", "latency"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["delta_pct"] == 50
    calls = []
    monkeypatch.setattr(server, "serve", lambda **kw: calls.append(kw))
    assert main([*args, "--no-open"]) == 0
    cfg = calls[0]
    assert not cfg["open_browser"]
    with server.build_server(port=0, catalog=cfg["catalog"]) as srv:
        listing = srv.catalog.listing()
        assert not listing["demo"]
        assert (listing["base"], listing["target"]) == ("otel-base", "otel-target")
    assert not list(Path(tmp_path).glob("*.jsonl"))


def test_documented_otlp_exports_are_language_neutral(capsys):
    folder = Path(__file__).resolve().parents[2] / "examples" / "otel"
    args = ["otel", str(folder / "before.json"), str(folder / "after.json")]
    assert main([*args, "--format", "json", "--fail-on", "latency"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["added"] == 1
    assert data["summary"]["output_drifts"] == 0
    assert data["summary"]["latency_regressions"] == 1
    assert main([*args, "--io", "--format", "json", "--fail-on", "output"]) == 1
    full = json.loads(capsys.readouterr().out)
    assert full["summary"]["output_drifts"] == 2
    solve = next(n for n in full["nodes"] if n["node_id"] == "route")
    assert solve["latency"]["delta_ms"] == 12
    assert solve["io_diff"]["output_ops"][0]["path"] == "/distance_m"
