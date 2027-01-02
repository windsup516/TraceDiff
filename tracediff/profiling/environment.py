"""A script's module search order and project-local module cache, scoped to one run."""

import os
import sys
from contextlib import contextmanager
from importlib.machinery import SourceFileLoader, all_suffixes
from pathlib import Path
from types import BuiltinFunctionType, FunctionType, ModuleType

from ..engine import TraceError


def import_roots(entry, root):
    """Distinguish paths we prepend from paths Python has already supplied."""
    safe = getattr(sys.flags, "safe_path", sys.flags.isolated)
    prepend = () if safe else tuple(dict.fromkeys((entry.parent, root)))
    visible = dict.fromkeys(prepend)
    # A src/ layout can shadow an analyzer dependency without any file of
    # that name beside the script. Do not add a path from the environment:
    # it must already be effective, and -I / -E must continue to ignore it.
    configured = os.getenv("PYTHONPATH")
    if configured and not sys.flags.ignore_environment:
        effective = {os.path.abspath(p) for p in sys.path if isinstance(p, str)}
        for part in configured.split(os.pathsep):
            if os.path.abspath(part) not in effective:
                continue
            folder = Path(part).resolve()
            if folder.is_dir() and os.access(folder, os.R_OK | os.X_OK):
                visible[folder] = None
    return prepend, tuple(visible)


def _local_names(roots):
    # Include dynamic imports and submodules of local packages, not just files
    # statically indexed for profiling. Never execute a module to discover it.
    suffixes = tuple(all_suffixes())
    for root in roots:
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.name.endswith(suffixes):
                    yield entry.name.partition(".")[0]
                elif entry.is_dir() and entry.name.isidentifier():
                    yield entry.name


def _affected_modules(local, preloaded):
    """Also release analyzer-loaded stdlib users of a shadowed import.

    For example argparse has already bound gettext.gettext to "_". Releasing
    gettext alone cannot change that binding. Walk plain module globals only,
    not arbitrary object attributes, and keep startup modules and native
    extensions intact. Never re-import these consumers during discovery.
    """
    if local.isdisjoint(sys.modules):
        return local
    users = {}
    for name, module in sys.modules.copy().items():
        root = name.partition(".")[0]
        if (
            root in preloaded
            or root not in sys.stdlib_module_names
            or type(module) is not ModuleType
            or not str(vars(module).get("__file__", "")).endswith(".py")
        ):
            continue
        for obj in tuple(vars(module).values()):
            if type(obj) is ModuleType:
                origin = vars(obj).get("__name__")
            elif type(obj) in (FunctionType, BuiltinFunctionType, type):
                origin = obj.__module__
            else:
                continue
            if isinstance(origin, str):
                users.setdefault(origin.partition(".")[0], set()).add(root)
    affected = set(local)
    pending = list(local)
    while pending:
        for user in users.get(pending.pop(), ()):
            if user not in affected:
                affected.add(user)
                pending.append(user)
    return affected


def python_prefix(startup):
    """Keep interpreter flags, never replay a CLI launcher or its arguments."""
    end = len(sys.orig_argv) - len(sys.argv) + 1
    if not startup or end < 2 or sys.orig_argv[end:] != sys.argv[1:]:
        # An embedded caller may have replaced argv. Preserve import restrictions
        # without replaying arbitrary options from its host application.
        prefix = [sys.executable]
        if sys.flags.isolated:
            prefix.append("-I")
        else:
            if sys.flags.ignore_environment:
                prefix.append("-E")
            if getattr(sys.flags, "safe_path", False):
                prefix.append("-P")
        if sys.flags.no_site:
            prefix.append("-S")
        return prefix

    prefix = sys.orig_argv[:1]
    options = iter(sys.orig_argv[1:end])
    for token in options:
        if not token.startswith("-") or token in ("--", "-"):
            break  # console script or zipapp
        if token == "--check-hash-based-pycs":
            prefix.extend((token, next(options)))
            continue
        for pos, flag in enumerate(token[1:], 1):
            if flag in "mc":
                # -Sm tracediff and -Smtracediff both leave -S. A runpy
                # launcher supplied via -c is not part of the workload either.
                if pos > 1:
                    prefix.append(token[:pos])
                return prefix
            if flag in "WX":
                # A warning filter or -X value can itself contain m or c.
                prefix.append(token)
                if pos == len(token) - 1:
                    prefix.append(next(options))
                break
        else:
            prefix.append(token)
    return prefix


def script_arguments(args):
    """Preserve argv[0] exactly, including a dash-prefixed filename."""
    boundary = ["--"] if args.script.startswith("-") else []
    return [*boundary, args.script, *args.arguments]


def native_environment(index):
    """The interpreter already adds the script directory, not an extra --root."""
    if len(index.prepend) < 2 or sys.flags.ignore_environment:
        return None
    path = str(index.root)
    existing = os.getenv("PYTHONPATH")
    if existing:
        path += os.pathsep + existing
    return {**os.environ, "PYTHONPATH": path}


@contextmanager
def script_environment(index, args, prefix, startup):
    """Temporarily release shadowed names, not the whole interpreter cache.

    Script execution, like sys.settrace and runpy, is for a trusted main-thread
    entry point, not isolation from arbitrary mutations of shared objects.
    """
    path, preloaded = startup or (sys.path, {"os", "io", "encodings", "site", "sys", "builtins"})
    local = set(_local_names(index.import_dirs)).difference(sys.builtin_module_names, preloaded)
    if startup:
        local = _affected_modules(local, preloaded)
    local.add("__main__")
    saved = {
        name: value for name, value in sys.modules.copy().items() if name.partition(".")[0] in local
    }
    old = sys.argv, sys.orig_argv, sys.path, sys.pycache_prefix, sys.dont_write_bytecode
    python = python_prefix(startup)
    filename = str(index.entry)
    # Compile before changing imports. No runpy / pkgutil imports should occur
    # in the target path. A script is not a package and has no module spec.
    try:
        code = compile(index.entry.read_bytes(), filename, "exec", dont_inherit=True)
    except SyntaxError as exc:
        raise TraceError(
            "SYNTAX_ERROR", f"{index.entry.name}:{exc.lineno} cannot be compiled"
        ) from exc
    script = ModuleType("__main__")
    # Bare exec() would insert a dict. Native scripts expose the builtins
    # module, including for code that calls __builtins__.sum(...) directly.
    script.__builtins__ = sys.modules["builtins"]
    script.__file__ = filename
    script.__cached__ = None
    script.__loader__ = SourceFileLoader("__main__", filename)
    try:
        for name in saved:
            del sys.modules[name]
        sys.modules["__main__"] = script
        sys.argv = [args.script, *args.arguments]
        sys.orig_argv = [*python, *script_arguments(args)]
        sys.path = [*map(str, index.prepend), *path]
        # Ignore same-second same-length edits hidden by timestamp bytecode.
        sys.dont_write_bytecode = True
        sys.pycache_prefix = str(prefix)
        yield code, script.__dict__
    finally:
        sys.argv, sys.orig_argv, sys.path, sys.pycache_prefix, sys.dont_write_bytecode = old
        for name in tuple(sys.modules):
            if name.partition(".")[0] in local:
                del sys.modules[name]
        sys.modules.update(saved)
