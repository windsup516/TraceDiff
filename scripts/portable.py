"""Build a deterministic portable CLI + dashboard using only Python's standard library."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "tracediff"


def version():
    tree = ast.parse((PKG / "__init__.py").read_text(encoding="utf-8"))
    return next(
        n.value.value
        for n in tree.body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "__version__"
    )


def build(directory):
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"TraceDiff-{version()}.pyz"
    if not (PKG / "static" / "index.html").is_file():
        raise RuntimeError("Build the frontend first")

    def put(name, data):
        entry = ZipInfo(name)
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)

    with ZipFile(path, "w") as archive:
        put("__main__.py", b"from tracediff.cli import main\nraise SystemExit(main())\n")
        put("LICENSE", (ROOT / "LICENSE").read_bytes())
        for file in sorted(PKG.rglob("*")):
            if not file.is_file() or file.is_symlink() or file.name.startswith("."):
                continue
            if (
                file.suffix == ".py"
                or file.is_relative_to(PKG / "static")
                or (file.is_relative_to(PKG / "demo" / "fixtures") and file.suffix == ".jsonl")
            ):
                put(file.relative_to(ROOT).as_posix(), file.read_bytes())
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    print(build(parser.parse_args().out))
