"""Unmodified, ordinary computation projects are first-class TraceDiff inputs."""

import json
import subprocess
import sys
from pathlib import Path

from tracediff import compare
from tracediff.storage.repository import Catalog

ROOT = Path(__file__).resolve().parents[2]


def invoke(project, *args, expected=0):
    output = project / "data"
    result = subprocess.run(
        [sys.executable, "-m", "tracediff", "run", "--dir", str(output), *args],
        cwd=ROOT,
        timeout=20,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result.stderr
    catalog = Catalog(output)
    return catalog.get(catalog.listing()["target"]), result


def rows(r):
    return {n["name"]: n for n in r["nodes"]}


def test_plain_compute_twice_with_nonexecuted_change(tmp_path):
    project = tmp_path / "计算 示例"
    project.mkdir()
    entry = project / "task.py"
    lib = project / "fees.py"
    entry.write_text(
        "import sys\nfrom fees import price\ndef invoice(n):\n    return sum(price(i) for i in range(n))\nprint(invoice(int(sys.argv[1])))\n"
    )
    lib.write_text("def price(n):\n    return n * 2\n\ndef unused():\n    return 42\n")
    first, one = invoke(tmp_path, "--lines", "--io", "--source", str(entry), "4")
    assert one.stdout.strip() == "12"
    # Same file length, same second. Do not accidentally import stale bytecode.
    lib.write_text("def price(n):\n    return n * 3\n\ndef unused():\n    return 43\n")
    second, two = invoke(tmp_path, "--lines", "--io", "--source", str(entry), "4")
    assert two.stdout.strip() == "18"
    assert first["meta"]["version"] != second["meta"]["version"]
    assert first["meta"]["case_id"] == second["meta"]["case_id"]
    price = rows(second)["price"]
    assert price["profile"]["calls"] == 4
    assert price["profile"]["line_metrics"][0][0:2] == [2, 4]
    assert price["output"] == [0, 3, 6, 9]
    assert price["parent_id"] == rows(second)["invoice"]["node_id"]
    report = compare(first, second)
    assert report["summary"]["code_changes"] == 2
    diff = {n["name"]: n for n in report["nodes"]}
    assert "code_changed" in diff["price"]["reasons"]
    assert "output_changed" in diff["invoice"]["reasons"]
    assert "code_changed" not in diff["invoice"]["reasons"]
    changes = {c["name"]: c for c in report["code_changes"]}
    assert changes["price"]["after_lines"] == [2] and changes["price"]["executed_after"]
    assert not changes["unused"]["executed_after"]
    assert "return n * 3" in json.dumps(changes)
    assert "price" in two.stderr and "unused" in two.stderr


def test_stable_when_only_comments_move(tmp_path):
    entry = tmp_path / "example.py"
    script = "def fee(x):\n    return x+1\nprint(fee(10))\n"
    entry.write_text(script)
    a, _ = invoke(tmp_path, str(entry))
    entry.write_text("# harmless comment\n" + script)
    b, _ = invoke(tmp_path, str(entry))
    report = compare(a, b)
    assert a["meta"]["version"] == b["meta"]["version"]
    assert report["code_changes"] == []


def test_default_capture_keeps_source_and_args_private(tmp_path):
    entry = tmp_path / "private.py"
    entry.write_text(
        "import sys\ndef work(customer):\n    return customer + 'private_marker_in_source'\nwork(sys.argv[1])"
    )
    data, _ = invoke(tmp_path, str(entry), "private_marker_arg")
    raw = json.dumps(data)
    assert "private_marker" not in raw and str(tmp_path) not in raw
    assert all(n["input"] is n["output"] is None for n in data["nodes"])


def test_aggregate_times_recursion_and_loop(tmp_path):
    entry = tmp_path / "normal.py"
    entry.write_text(
        "import time\ndef wait():\n    time.sleep(.004)\ndef visit(n):\n    wait()\n    if n: visit(n-1)\nvisit(3)\n"
    )
    data, _ = invoke(tmp_path, str(entry))
    n = rows(data)
    assert n["visit"]["profile"]["calls"] == 4
    assert n["wait"]["profile"]["calls"] == 4
    assert n["visit"]["latency_ms"] >= n["wait"]["latency_ms"] >= 12
    assert n["visit"]["profile"]["self_ms"] < n["visit"]["latency_ms"]
    assert n["visit"]["latency_ms"] <= data["meta"]["duration_ms"]
    assert n["visit"]["parent_id"] != n["visit"]["node_id"]
    assert len(n["wait"]["profile"]["intervals"]) == 4


def test_equal_output_after_refactor_detected(tmp_path):
    entry = tmp_path / "clean.py"
    entry.write_text("def f(x):\n    return x * 2\nf(3)")
    a, _ = invoke(tmp_path, "--io", str(entry))
    entry.write_text("def f(x):\n    return x + x\nf(3)")
    b, _ = invoke(tmp_path, "--io", str(entry))
    item = rows(compare(a, b, min_delta_ms=1000))["f"]
    assert item["reasons"] == ["code_changed"]
    assert item["status"] == "changed"


def test_preserve_failure_and_exit_code(tmp_path):
    entry = tmp_path / "errors.py"
    entry.write_text("def crash():\n    raise ValueError('oops-local')\ncrash()")
    data, process = invoke(tmp_path, str(entry), expected=1)
    assert data["meta"]["status"] == "error"
    assert rows(data)["crash"]["error"]["type"] == "ValueError"
    assert "oops-local" in process.stderr and "oops-local" not in json.dumps(data)
    entry.write_text("import sys\nsys.exit(7)")
    data, _ = invoke(tmp_path, str(entry), expected=7)
    assert data["meta"]["status"] == "error"


def test_methods_nested_names_and_callcount_change(tmp_path):
    entry = tmp_path / "classes.py"
    entry.write_text(
        "import sys\nclass A:\n    def inc(self,x): return x+1\ndef run():\n    a=A()\n    for i in range(int(sys.argv[1])): a.inc(i)\nrun()"
    )
    a, _ = invoke(tmp_path, "--case", "calc", str(entry), "2")
    b, _ = invoke(tmp_path, "--case", "calc", str(entry), "3")
    report = compare(a, b)
    assert "calls_changed" in rows(report)["A.inc"]["reasons"]


def test_failure_to_parse_does_not_pollute_data(tmp_path):
    p = tmp_path / "broken.py"
    p.write_text("def ?")
    out = tmp_path / "data"
    r = subprocess.run(
        [sys.executable, "-m", "tracediff", "run", "--dir", str(out), str(p)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert r.returncode == 2
    assert "SYNTAX" in r.stderr
    assert not list(out.rglob("*.jsonl"))
