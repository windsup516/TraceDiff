import json
import re
from pathlib import Path

from tracediff import __version__
from tracediff.cli import main
from tracediff.demo import scenarios

ROOT = Path(__file__).resolve().parents[2]
READMES = (ROOT / "README.md", ROOT / "README.zh-CN.md")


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
    for doc in [*READMES, *ROOT.glob("docs/*.md")]:
        for href in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
            if href.startswith(("http", "#")):
                continue
            assert (doc.parent / href.split("#")[0]).is_file(), href


def test_readme_quickstart_matches_demo(capsys):
    args = ["diff", "demo-v1", "demo-v2", "--demo", "--format", "impact"]
    assert main(args) == 0
    findings = json.loads(capsys.readouterr().out)["findings"]
    for doc, translation, lang in zip(READMES, reversed(READMES), ("en", "zh"), strict=True):
        text = doc.read_text(encoding="utf-8")
        assert f"]({translation.name})" in text.splitlines()[0]
        assert f"](docs/screenshots/index-rebuild-{lang}.png)" in text
        # Compare the published excerpt with the CLI, without executing Markdown as shell code.
        command = "python3 -m tracediff " + " ".join(args)
        assert text.split("```bash\n", 1)[1].split("\n```", 1)[0] == command
        excerpt = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
        assert excerpt in findings and excerpt["node_id"] == "router"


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
