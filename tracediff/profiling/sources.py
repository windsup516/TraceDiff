"""Discover the local import closure. Store fingerprints, not raw source, by default."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import tokenize
from pathlib import Path

from ..engine import TraceError


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:20]


class SourceIndex:
    """Map runtime frames to stable file/qualified-name keys without line numbers."""

    def __init__(self, entry, root=None, include_source=False):
        self.entry = Path(entry).resolve()
        self.root = Path(root).resolve() if root else self.entry.parent
        if (
            not self.entry.is_file()
            or self.entry.suffix != ".py"
            or not self.entry.is_relative_to(self.root)
        ):
            raise TraceError(
                "INVALID_SCRIPT", "Expected an existing .py file under the project root"
            )
        self.include_source = include_source
        self.symbols = {}
        self.lookup = {}
        self.paths = set()
        self.pending = {self.entry}
        self.total_bytes = 0
        while self.pending:
            path = self.pending.pop()
            if path not in self.paths:
                self._index(path)
        self.version = "rev-" + digest(sorted((k, v["hash"]) for k, v in self.symbols.items()))[:10]

    def _imports(self, path, tree):
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [a.name for a in node.names]
                bases = [self.entry.parent, self.root]
            elif isinstance(node, ast.ImportFrom):
                base = path.parent
                for _ in range(max(0, node.level - 1)):
                    base = base.parent
                bases = [base] if node.level else [self.entry.parent, self.root]
                imports = [node.module or ""]
                imports.extend(
                    ".".join(filter(None, [node.module, a.name]))
                    for a in node.names
                    if a.name != "*"
                )
            else:
                continue
            for folder in bases:
                if not folder.is_relative_to(self.root):
                    continue
                for name in imports:
                    if not name:
                        continue
                    candidate = folder
                    for part in name.split("."):
                        candidate = candidate / part
                        for p in (candidate.with_suffix(".py"), candidate / "__init__.py"):
                            if p.is_file():
                                actual = p.resolve()
                                if actual.is_relative_to(self.root) and actual not in self.paths:
                                    self.pending.add(actual)

    def _index(self, path):
        self.paths.add(path)
        rel = path.relative_to(self.root).as_posix()
        self.total_bytes += path.stat().st_size
        if self.total_bytes > 8 * 1024 * 1024 or len(self.paths) > 512:
            raise TraceError(
                "PROJECT_TOO_LARGE", "Use a smaller script root or explicit trace_node scopes"
            )
        try:
            with tokenize.open(path) as file:
                source = file.read()
            tree = ast.parse(source, filename=rel)
        except (SyntaxError, UnicodeError) as exc:
            if path != self.entry:
                return  # A conditional import might never be reached.
            raise TraceError(
                "SYNTAX_ERROR", f"{rel}:{getattr(exc, 'lineno', 1)} cannot be parsed"
            ) from exc
        self._imports(path, tree)
        lines = source.split("\n")
        owners = {}
        symbols = []

        def add(qualname, first, last, code_name):
            label = rel if not qualname else ".".join(qualname)
            base = rel + "::" + (".".join(qualname) or "<module>")
            key = base
            i = 1
            while key in self.symbols:
                i += 1
                key = f"{base}#{i}"
            item = {
                "id": key,
                "name": label,
                "file": rel,
                "line": first,
                "end_line": last,
                "lines": [],
            }
            self.symbols[key] = item
            symbols.append(item)
            self.lookup[(str(path), code_name, first)] = key
            for line in range(first, last + 1):
                owners[line] = item
            if path == self.entry and not qualname:
                self.root_key = key
            return key

        add([], 1, max(1, len(lines)), "<module>")

        def visit(node, parents):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = [*parents, child.name]
                    lineno = min([child.lineno] + [d.lineno for d in child.decorator_list])
                    add(name, lineno, child.end_lineno, child.name)
                    visit(child, name)
                elif isinstance(child, ast.ClassDef):
                    visit(child, [*parents, child.name])
                else:
                    visit(child, parents)

        visit(tree, [])
        tokens = {}
        depth = 0
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.INDENT:
                depth += 1
            elif tok.type == tokenize.DEDENT:
                depth -= 1
            elif tok.type not in {
                tokenize.COMMENT,
                tokenize.NL,
                tokenize.NEWLINE,
                tokenize.ENDMARKER,
            }:
                # A multiline string may be edited without touching its first line.
                for offset, part in enumerate(tok.string.split("\n")):
                    tokens.setdefault(tok.start[0] + offset, []).append([depth, tok.type, part])
        for no, parts in tokens.items():
            if no in owners:
                line = [no, digest(parts)]
                if self.include_source:
                    line.append(lines[no - 1][:500])
                owners[no]["lines"].append(line)
        for symbol in symbols:
            symbol["hash"] = digest([line[1] for line in symbol["lines"]])

    def stamp(self):
        return file_stamp(self.paths)


def file_stamp(paths):
    def stat(path):
        try:
            info = path.stat()
            return info.st_mtime_ns, info.st_size, info.st_ino
        except OSError:
            return None

    return tuple((str(path), stat(path)) for path in sorted(paths))
