import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

from scripts.portable import build

ROOT = Path(__file__).resolve().parents[2]


def test_reproducible_zipapp_and_real_offline_dashboard(tmp_path):
    pyz = build(tmp_path)
    assert pyz.read_bytes() == build(tmp_path / "again").read_bytes()
    assert pyz.stat().st_size < 1024 * 1024
    cmd = [sys.executable, "-I", str(pyz)]
    result = subprocess.run(
        [*cmd, "diff", "--demo", "demo-v1", "demo-v2", "--format", "json"],
        check=True,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        timeout=15,
    )
    assert json.loads(result.stdout)["summary"]["changed"] == 2
    with subprocess.Popen(
        [*cmd, "demo", "--port", "0", "--no-open"], cwd=tmp_path, stdout=subprocess.PIPE
    ) as process:
        try:
            process.stdout.readline()
            url = process.stdout.readline().decode().strip()
            assert url.startswith("http://127.0.0.1:")
            with urlopen(url, timeout=5) as response:
                page = response.read().decode()
            resources = re.findall(r'(?:href|src)="(/[^"]+)"', page)
            assert any(x.endswith(".js") for x in resources)
            for resource in resources:
                with urlopen(url.rstrip("/") + resource, timeout=5) as response:
                    assert response.read()
            with urlopen(url + "api/diff?base=demo-v1&target=demo-429", timeout=5) as response:
                assert json.load(response)["summary"]["error"] == 1
        finally:
            process.terminate()
            process.wait(timeout=5)


def test_command_line_outside_package_dir(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "tracediff.demo", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == 0 and len(list(tmp_path.glob("*.jsonl"))) == 3
