import json
import re
from pathlib import Path

from tracediff import __version__
from tracediff.demo import scenarios

ROOT = Path(__file__).resolve().parents[2]


def test_release_metadata_consistent():
    assert 'version = "' + __version__ + '"' in (ROOT / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert (
        json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))["version"]
        == __version__
    )
    assert (ROOT / "tracediff/static/INTER-LICENSE.txt").is_file()
    notices = (ROOT / "tracediff/static/THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "@xyflow/react" in notices and "lucide-react" in notices
    for doc in [ROOT / "README.md", *ROOT.glob("docs/*.md")]:
        for href in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
            if href.startswith(("http", "#")):
                continue
            assert (doc.parent / href.split("#")[0]).is_file(), href


def test_schema_and_records_are_in_sync():
    schema = json.loads((ROOT / "docs/schema.json").read_text(encoding="utf-8"))
    for run in scenarios():
        for record in [*run["nodes"], run["meta"]]:
            variant = schema["$defs"]["node" if record["type"] == "node" else "footer"]
            assert not set(schema["required"] + variant["required"]) - record.keys()
            assert record["schema_version"] == schema["properties"]["schema_version"]["const"]


def test_bundled_dashboard_needs_no_external_assets():
    index = (ROOT / "tracediff/static/index.html").read_text(encoding="utf-8")
    links = re.findall(r'(?:href|src)="([^"]+)"', index)
    assert links and all(link.startswith("/") and not link.startswith("//") for link in links)
    for link in links:
        assert (ROOT / "tracediff/static" / link.lstrip("/")).is_file()
