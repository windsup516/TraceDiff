"""Discover the local import closure. Store fingerprints, not raw source, by default."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import tokenize
from pathlib import Path

from ..engine import TraceError
from .environment import import_roots
from .lifetime import CACHED_LOCALS, SYNC_LOCALS, closure_hints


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
        self.prepend, self.import_dirs = import_roots(self.entry, self.root)
        self.symbols = {}
        self.lookup = {}
        # Local-only hints: a sibling closure can write a cell materialized
        # by a read of f_locals. Never serialize names into the source index.
        self.nonlocals = {}
        self.needs_native = False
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
                bases = self.import_dirs
            elif isinstance(node, ast.ImportFrom):
                base = path.parent
                for _ in range(max(0, node.level - 1)):
                    base = base.parent
                bases = [base] if node.level else self.import_dirs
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
        # A declaration is executed by its enclosing module, class or
        # function. Only its suite belongs to the new frame. Keep the header
        # in statement order: moving it past an assignment can change defaults.
        owners = {}
        inline = {}
        bindings = {}
        symbols = []

        def add(qualname, first, last, code_name, scope):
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
                "scope": scope,
                "lines": [],
            }
            self.symbols[key] = item
            symbols.append(item)
            self.lookup[(str(path), code_name, first)] = key
            return item

        module = add([], 1, max(1, len(lines)), "<module>", "module")
        if path == self.entry:
            self.root_key = module["id"]

        def declaration_start(node):
            # A parenthesized decorator can begin above the expression's AST line.
            if not getattr(node, "decorator_list", None):
                return node.lineno
            no = node.decorator_list[0].lineno
            while no > 1 and not lines[no - 1].lstrip().startswith("@"):
                no -= 1
            return no

        def visit(node, parents, enclosing):
            for child in ast.iter_child_nodes(node):
                if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    visit(child, parents, enclosing)
                    continue
                name = [*parents, child.name]
                first = min([child.lineno] + [d.lineno for d in child.decorator_list])
                scope = "class" if isinstance(child, ast.ClassDef) else "function"
                item = add(name, first, child.end_lineno, child.name, scope)
                body = child.body[0]
                # The first statement of a class or outer function may itself
                # be decorated. Its @ lines already execute in the new frame.
                start = declaration_start(body)
                for no in range(declaration_start(child), start + 1):
                    phase = "decorator" if no < child.lineno else "definition"
                    bindings[no] = (enclosing, phase, item["name"])
                # AST columns are UTF-8 byte offsets; tokenize counts characters.
                # A single physical line can belong to two distinct frames.
                if not isinstance(body, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    column = len(lines[body.lineno - 1].encode()[: body.col_offset].decode())
                    inline[body.lineno] = (column, enclosing)
                for no in range(start, child.end_lineno + 1):
                    owners[no] = item
                visit(child, name, item)

        visit(tree, [], module)
        if (SYNC_LOCALS or CACHED_LOCALS) and any(
            isinstance(n, (ast.Nonlocal, ast.NamedExpr)) for n in ast.walk(tree)
        ):
            try:
                code = compile(tree, str(path), "exec", dont_inherit=True)
            except SyntaxError:
                # An invalid conditional import might never execute. The
                # entry point's compiler will report genuine syntax errors.
                pass
            else:
                hints, needs_native = closure_hints(code)
                self.needs_native |= SYNC_LOCALS and needs_native
                for key, names in hints.items():
                    if names and key in self.lookup:
                        self.nonlocals[self.lookup[key]] = names
        tokens = {}
        depth = brackets = 0
        previous = None
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in (tokenize.NEWLINE, tokenize.NL, tokenize.COMMENT):
                previous = None
            elif tok.type == tokenize.INDENT:
                depth += 1
            elif tok.type == tokenize.DEDENT:
                depth -= 1
            elif tok.type != tokenize.ENDMARKER:
                # tokenize discards a backslash joining two physical lines.
                # Only mark the joined line: ordinary newlines (including EOF),
                # comments and continuations inside brackets keep their hashes.
                if previous and not brackets and previous[1] < tok.start[0]:
                    tokens[previous].append([depth, tokenize.NEWLINE, "join"])
                if tok.type == tokenize.OP:
                    brackets += (tok.string in "([{") - (tok.string in ")]}")
                # A multiline string may be edited without touching its first line.
                for offset, part in enumerate(tok.string.split("\n")):
                    no = tok.start[0] + offset
                    owner = owners.get(no, module)
                    if no in inline and not offset and tok.start[1] < inline[no][0]:
                        owner = inline[no][1]
                    previous = (owner["id"], no)
                    tokens.setdefault(previous, []).append([depth, tok.type, part])
        for (key, no), parts in tokens.items():
            symbol = self.symbols[key]
            line = [no, digest(parts)]
            if self.include_source:
                line.append(lines[no - 1][:500])
            symbol["lines"].append(line)
            if no in bindings and bindings[no][0] is symbol:
                symbol.setdefault("bindings", []).append([no, *bindings[no][1:]])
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
