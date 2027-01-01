"""Explicit local edit/run loop. The HTTP server cannot request a run."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from ..engine import TraceError
from ..server import build_server
from ..storage.writer import trace_dir
from .hits import require_monitoring
from .runner import case_id
from .sources import SourceIndex, file_stamp


def command(args, case, directory):
    cli = Path(sys.argv[0]).resolve()
    prefix = [str(cli)] if cli.suffix == ".pyz" else ["-m", "tracediff"]
    # A save must not re-enable the project directory or site configuration
    # when the watcher was started with isolated/safe import semantics.
    flags = []
    if sys.flags.isolated:
        flags.append("-I")
    else:
        if sys.flags.ignore_environment:
            flags.append("-E")
        if getattr(sys.flags, "safe_path", False):
            flags.append("-P")
    if sys.flags.no_site:
        flags.append("-S")
    cmd = [sys.executable, *flags, *prefix, "run", "--dir", str(directory), "--case", case]
    if args.root:
        cmd.extend(["--root", args.root])
    if args.label:
        cmd.extend(["--label", args.label])
    if args.io_limit is not None:
        cmd.extend(["--io-limit", str(args.io_limit)])
    for flag in ("source", "io", "lines", "hits"):
        if getattr(args, flag):
            cmd.append("--" + flag)
    return [*cmd, args.script, *args.arguments]


def watch(args):
    if args.hits:
        require_monitoring()
    index = SourceIndex(args.script, args.root)
    case = case_id(args, index)
    directory = trace_dir(args.dir, for_write=True)
    cmd = command(args, case, directory)
    with build_server(port=args.port, directory=directory) as srv:
        url = f"http://127.0.0.1:{srv.server_port}/"

        def update(revision, busy, exit_code):
            srv.watch_state = {
                "case_id": case,
                "revision": revision,
                "busy": busy,
                "exit_code": exit_code,
            }

        update(0, True, None)
        thread = threading.Thread(
            target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )
        thread.start()
        print(
            f"TraceDiff · watching {args.script} · runs on save\n{url}\nCtrl+C to stop", flush=True
        )
        revision = 0
        paths = index.paths
        try:
            while True:
                before = file_stamp(paths)
                update(revision, True, None)
                result = subprocess.run(cmd, check=False)
                revision += 1
                update(revision, False, result.returncode)
                if revision == 1 and not args.no_open:
                    webbrowser.open(url)
                try:
                    updated = SourceIndex(args.script, args.root)
                except (TraceError, OSError):
                    updated = None
                if updated and file_stamp(paths) == before:
                    paths = updated.paths
                    before = file_stamp(paths)
                while file_stamp(paths) == before:
                    time.sleep(0.4)
                # Debounce editor autosave and atomic replacements before starting one child.
                while True:
                    pending = file_stamp(paths)
                    time.sleep(0.35)
                    if file_stamp(paths) == pending:
                        break
        except KeyboardInterrupt:
            print("\nStopped.", flush=True)
        finally:
            srv.shutdown()
            thread.join(3)
    return 0
