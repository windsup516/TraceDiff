import json
import threading
from contextlib import contextmanager
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tracediff.cli import main
from tracediff.demo import scenarios, write_demo
from tracediff.demo.generator import dump_run
from tracediff.server import build_server


@contextmanager
def running_server(**options):
    with build_server(port=0, **options) as srv:
        thread = threading.Thread(
            target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        try:
            yield "http://127.0.0.1:" + str(srv.server_port)
        finally:
            srv.shutdown()
            thread.join(2)


@pytest.fixture
def server():
    with running_server(demo=True) as url:
        yield url


def fetch(server, url, **kwargs):
    req = Request(server + url, **kwargs)
    with urlopen(req, timeout=5) as resp:
        assert resp.headers["Cache-Control"] == "no-store"
        return json.load(resp)


def test_server_refreshes_original_directory_after_chdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "work").mkdir()
    records = tmp_path / "records"
    with running_server(directory="records") as url:
        assert fetch(url, "/api/runs")["runs"] == []
        monkeypatch.chdir(tmp_path / "work")
        write_demo(records)
        assert fetch(url, "/api/runs")["target"] == "demo-v2"
        assert fetch(url, "/api/runs/demo-v1") == scenarios()[0]
        (records / "demo-v2.jsonl").unlink()
        assert fetch(url, "/api/runs")["target"] == "demo-v1"


def test_http_reads(server):
    assert fetch(server, "/api/health")["status"] == "ok"
    assert fetch(server, "/api/runs")["demo"]
    assert fetch(server, "/api/runs/demo-v2")["meta"]["node_count"] == 5
    diff = fetch(server, "/api/diff?base=demo-v1&target=demo-v2&threshold_pct=60")
    assert not diff["summary"]["latency_regressions"]
    result = fetch(server, "/api/trends?base=v1&target=v2&case=chat-normal")
    assert result["overall"]["target"]["n"] == 20
    assert next(n for n in result["nodes"] if n["node_id"] == "router")["signal"] == "regression"


def test_preview_upload_only_in_memory(server):
    a, b, _ = scenarios()
    body = json.dumps({"base": dump_run(a), "target": dump_run(b)}).encode()
    result = fetch(
        server,
        "/api/preview?ignore=/output/provider",
        data=body,
        headers={"Content-Type": "application/json", "Origin": server},
    )
    assert result["summary"]["output_drifts"] == 1
    assert result["config"]["ignore"] == ["/output/provider"]


@pytest.mark.parametrize(
    "path,headers,code",
    [
        ("/api/diff", {}, 400),
        ("/api/runs/missing", {}, 404),
        ("/api/diff?base=demo-v1&target=demo-v2&threshold_pct=NaN", {}, 400),
        ("/api/runs", {"Host": "unrelated.invalid"}, 403),
        ("/api/runs", {"Origin": "https://unrelated.invalid"}, 403),
        ("/api/unknown", {}, 404),
    ],
)
def test_http_errors(server, path, headers, code):
    with pytest.raises(HTTPError) as exc:
        fetch(server, path, headers=headers)
    assert exc.value.code == code
    assert json.load(exc.value)["error"]["code"]


def test_cli_files_and_gate(tmp_path, capsys):
    write_demo(tmp_path)
    args = ["diff", str(tmp_path / "demo-v1.jsonl"), str(tmp_path / "demo-v2.jsonl")]
    assert main(args + ["--fail-on", "error"]) == 0
    assert "router" in capsys.readouterr().out
    assert main(args + ["--fail-on", "error,latency,output", "--format", "json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["gate"]["failed"] == ["latency", "output"]
    assert main(args + ["--max-total-ms", "223", "--format", "markdown"]) == 1
    md = capsys.readouterr().out
    assert "224" in md and "model-large" not in md and "Vector search" not in md
    assert main(args + ["--threshold", "-2"]) == 2
    assert "INVALID_THRESHOLD" in capsys.readouterr().err
    assert main(["validate", args[1]]) == 0


def test_cli_demo_and_trends(capsys):
    assert main(["list", "--demo", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["target"] == "demo-v2"
    assert main(["diff", "demo-v1", "demo-429", "--demo", "--fail-on", "error"]) == 1
    assert "gateway" in capsys.readouterr().out
    assert (
        main(
            [
                "trends",
                "v1",
                "v2",
                "--demo",
                "--case",
                "chat-normal",
                "--fail-on",
                "regression",
                "--format",
                "json",
            ]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["gate"]["failed"] == ["regression"]


def test_preview_preserves_raw_timing_without_a_spurious_slowdown(server, run, node):
    stamp = {"collector": "settrace", "lines": False, "io": True}
    a = run(node("run", None), duration_ms=100, measurement=stamp)
    b = run(
        node("run", None, latency_ms=900), duration_ms=900, measurement={**stamp, "lines": True}
    )
    result = fetch(
        server,
        "/api/preview",
        data=json.dumps({"base": dump_run(a), "target": dump_run(b)}).encode(),
        headers={"Content-Type": "application/json", "Origin": server},
    )
    assert result["summary"]["trend"] == "incomparable"
    assert result["summary"]["delta_pct"] == 800
    assert result["warnings"] == ["CAPTURE_MODE_MISMATCH"]


def test_trends_rejects_same_version_in_cli_and_http(server, capsys):
    assert (
        main(
            [
                "trends",
                "v1",
                "v1",
                "--demo",
                "--case",
                "chat-normal",
                "--fail-on",
                "regression,insufficient,skipped",
                "--format",
                "json",
            ]
        )
        == 2
    )
    message = capsys.readouterr()
    assert not message.out and "SAME_VERSION" in message.err
    with pytest.raises(HTTPError) as exc:
        fetch(server, "/api/trends?base=v1&target=v1&case=chat-normal")
    assert exc.value.code == 400
    assert json.load(exc.value)["error"]["code"] == "SAME_VERSION"
