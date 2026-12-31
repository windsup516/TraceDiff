"""Keep CLI dependencies separate from a project's own import search path."""

import os
import sys


def main():
    # Only the entry point changes path precedence; an imported SDK never does.
    original = sys.path
    startup = frozenset(sys.modules) - {"tracediff", "runpy"}
    stdlib = getattr(sys, "_stdlib_dir", None) or os.path.dirname(os.__file__)
    # The first entry added by -m / a console script / a zipapp is the tool's,
    # not the workload's. Keep the user's remaining paths, including PYTHONPATH.
    # Python still prepends a zipapp in isolated mode, unlike a script or -m.
    safe = getattr(sys.flags, "safe_path", sys.flags.isolated)
    archive = getattr(__loader__, "archive", None)
    target = original[1:] if not safe or (original and original[0] == archive) else original
    try:
        sys.path = [stdlib, os.path.join(stdlib, "lib-dynload"), *original]
        from .cli import main as run

        return run(startup=(target, startup))
    finally:
        sys.path = original


if __name__ == "__main__":
    raise SystemExit(main())
