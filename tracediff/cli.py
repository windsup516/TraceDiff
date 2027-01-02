"""TraceDiff command line. Exit: 0 success, 1 policy failure, 2 usage/data error."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import TraceError, __version__, compare, load_run, trends
from .engine.measurement import DEFAULT_IO_LIMIT, MAX_IO_LIMIT
from .impact import impact
from .report import gate, report
from .storage.repository import Catalog
from .suite import DEFAULT_SUITE_GATE, format_suite, suite


class _Script(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        # Parse as one positional: a separate "script" positional consumes
        # the first literal -- *after* the name. Only a leading -- belongs
        # to TraceDiff (argparse already strips it on Python 3.12+).
        if values[0] == "--":
            values = values[1:]
        if not values:
            parser.error("expected a Python script")
        namespace.script, *namespace.arguments = values


def parser():
    root = argparse.ArgumentParser(
        prog="tracediff", description="Compare programs, outputs and step timings of two local runs"
    )
    root.add_argument("--version", action="version", version=__version__)
    subs = root.add_subparsers(dest="cmd", required=True)
    for cmd, help_text in (
        ("demo", "Open the offline sample dashboard"),
        ("serve", "Browse local JSONL files"),
    ):
        p = subs.add_parser(cmd, help=help_text)
        if cmd == "serve":
            p.add_argument("--dir", help="Trace directory, default: .tracediff/traces")
        p.add_argument("--port", type=int, default=8765, help="Use 0 for a free port")
        p.add_argument("--no-open", action="store_true")
    for cmd, help_text in (
        ("list", "List completed runs"),
        ("otel", "Compare two complete OTLP/JSON files from any language"),
        ("diff", "Compare run IDs or JSONL paths"),
        (
            "suite",
            "Check the latest matching run per case; fail on missing,error,output,warning by default",
        ),
        ("trends", "Compare repeated runs of two versions for one case"),
    ):
        p = subs.add_parser(cmd, help=help_text)
        if cmd == "otel":
            p.add_argument(
                "--io",
                action="store_true",
                help="Read explicit tracediff.input and tracediff.output string attributes",
            )
            p.add_argument("--case", default="otel")
            p.add_argument("--port", type=int, default=0)
            p.add_argument("--no-open", action="store_true")
        else:
            sources = p.add_mutually_exclusive_group()
            sources.add_argument("--demo", action="store_true", help="Use bundled runs in memory")
            sources.add_argument("--dir", help="Directory of collected traces")
        p.add_argument(
            "--format",
            choices=["text", "json"]
            + ([] if cmd == "list" else ["markdown"])
            + (["web"] if cmd == "otel" else [])
            + (["impact"] if cmd in {"otel", "diff"} else []),
            default=None if cmd == "otel" else "text",
            help="Default: web for interactive OTLP, text for CI rules"
            if cmd == "otel"
            else "Default: text",
        )
        if cmd == "list":
            continue
        source = (
            "OTLP/JSON path" if cmd == "otel" else "Version" if cmd != "diff" else "Run ID or path"
        )
        p.add_argument("base", help=source)
        p.add_argument("target", help=source)
        p.add_argument(
            "--threshold",
            type=float,
            default=20,
            help="Regression above this percentage (default 20)",
        )
        p.add_argument(
            "--min-delta-ms",
            type=float,
            default=0,
            help="Also require an absolute increase above this value",
        )
        p.add_argument(
            "--fail-on",
            default=DEFAULT_SUITE_GATE if cmd == "suite" else "",
            help="Comma-separated: "
            + ("missing,new," if cmd == "suite" else "")
            + (
                "regression,watch,insufficient,error,incomparable,skipped"
                if cmd == "trends"
                else "error,latency,total,input,output,code,uncovered,removed,topology,warning,incomparable,ambiguous,skipped"
            ),
        )
        if cmd == "trends":
            p.add_argument("--case", default="default")
            p.add_argument("--limit", type=int, default=20)
            p.add_argument("--min-samples", type=int, default=5)
        else:
            p.add_argument("--max-total-ms", type=float)
            p.add_argument(
                "--ignore",
                action="append",
                default=[],
                help="Repeatable /input/... or /output/... pointer",
            )
    p = subs.add_parser(
        "exec",
        help="Time any local command; optionally compare stdout or named steps",
        description="Run a command directly, without a shell. Put TraceDiff options before --.",
        epilog=(
            "Example: tracediff exec --case bill --label v1 --stdout json -- node bill.js. "
            "Run again after editing, then launch TraceDiff without arguments to see both runs."
        ),
    )
    p.add_argument("--dir", help="Trace directory")
    p.add_argument("--case", help="Stable case ID; defaults to a command fingerprint")
    p.add_argument("--label", help="Version label; defaults to a unique run label")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--stdout",
        choices=["text", "json"],
        help="Forward stdout and record up to 64 KiB of complete UTF-8 output",
    )
    mode.add_argument(
        "--steps",
        action="store_true",
        help="Read named events from the private TRACEDIFF_STEPS file",
    )
    p.add_argument(
        "--io",
        action="store_true",
        help="With --steps, capture explicit step input and output fields",
    )
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- PROGRAM [ARG ...]")
    for cmd, help_text in (
        ("run", "Run a Python calculation and compare with the previous run"),
        ("watch", "Rerun a trusted, repeatable Python script on save and update the dashboard"),
    ):
        # Python 3.10–3.11 check ambiguous prefixes even inside the
        # script's argument list. Only accept full TraceDiff option names.
        p = subs.add_parser(cmd, help=help_text, allow_abbrev=False)
        p.add_argument("--dir", help="Trace directory")
        p.add_argument(
            "--case",
            help="Stable scenario ID; default is relative script name and argument fingerprint",
        )
        p.add_argument("--label", help="Set a version label instead of the project fingerprint")
        p.add_argument("--root", help="Local import root, defaults to the script directory")
        p.add_argument(
            "--io",
            action="store_true",
            help=f"Record input/output samples per function (default: first {DEFAULT_IO_LIMIT})",
        )
        p.add_argument(
            "--io-limit",
            type=int,
            metavar="N",
            help=f"With --io, retain the first N calls per function (1-{MAX_IO_LIMIT})",
        )
        p.add_argument(
            "--source",
            action="store_true",
            help="Store local source snippets in traces; private projects only",
        )
        detail = p.add_mutually_exclusive_group()
        detail.add_argument(
            "--hits",
            action="store_true",
            help="Record which lines ran, without hit counts or line timings (Python 3.12+)",
        )
        detail.add_argument(
            "--lines", action="store_true", help="Measure per-line self time (higher overhead)"
        )
        if cmd == "watch":
            p.add_argument("--port", type=int, default=0)
            p.add_argument("--no-open", action="store_true")
        p.add_argument(
            "script",
            action=_Script,
            nargs=argparse.PARSER,
            help="Python entry point and its arguments",
        )
    v = subs.add_parser("validate", help="Check one or more JSONL files")
    v.add_argument("paths", nargs="+")
    return root


def _run(args, startup):
    if (
        args.cmd in ("run", "watch")
        and args.io_limit is not None
        and (not args.io or not 1 <= args.io_limit <= MAX_IO_LIMIT)
    ):
        raise TraceError("INVALID_IO_LIMIT", f"Use --io with --io-limit 1..{MAX_IO_LIMIT}")
    if args.cmd in ("serve", "demo"):
        from .server import serve

        serve(
            directory=getattr(args, "dir", None),
            demo=args.cmd == "demo",
            port=args.port,
            open_browser=not args.no_open,
        )
        return 0
    if args.cmd == "exec":
        from .command import execute

        return execute(args)
    if args.cmd == "run":
        from .profiling.runner import execute

        return execute(args, startup=startup)
    if args.cmd == "watch":
        from .profiling.watch import watch

        return watch(args)
    if args.cmd == "validate":
        for path in args.paths:
            r = load_run(path)
            print(f"OK  {r['meta']['run_id']}  {len(r['nodes'])} nodes")
        return 0
    if args.cmd == "otel":
        from .otel import read_otel

        store = Catalog.pair(
            read_otel(args.base, "base", args.case, with_io=args.io),
            read_otel(args.target, "target", args.case, with_io=args.io),
        )
        rules = (
            args.fail_on
            or args.max_total_ms is not None
            or args.ignore
            or args.threshold != 20
            or args.min_delta_ms
        )
        # A policy command should finish with an exit code, never open a server.
        if args.format is None:
            args.format = "text" if rules else "web"
        if args.format == "web":
            if rules:
                raise TraceError(
                    "INVALID_FORMAT",
                    "Use --format text, json, impact or markdown for CLI rules. The dashboard has its own controls.",
                )
            from .server import serve

            serve(catalog=store, port=args.port, open_browser=not args.no_open)
            return 0
    else:
        store = Catalog.demo() if args.demo else Catalog(args.dir)
    if args.cmd == "list":
        listing = store.listing()
        if args.format == "json":
            print(json.dumps(listing, ensure_ascii=False, indent=2))
        else:
            for row in listing["runs"]:
                print(
                    row["run_id"],
                    row["version"],
                    row["case_id"],
                    row["started_at"],
                    row["status"],
                    sep="\t",
                )
            for issue in listing["issues"]:
                print(issue["code"], issue.get("file", issue.get("id")), file=sys.stderr)
        return 0
    config = {"threshold_pct": args.threshold, "min_delta_ms": args.min_delta_ms}
    if args.cmd == "suite":
        result = suite(
            store,
            args.base,
            args.target,
            fail_on=args.fail_on,
            max_total_ms=args.max_total_ms,
            ignore=args.ignore,
            **config,
        )
        print(
            json.dumps(result, ensure_ascii=False, indent=2)
            if args.format == "json"
            else format_suite(result, args.format == "markdown")
        )
        return int(bool(result["failed"]))
    if args.cmd == "otel":
        result = compare(
            store.get("otel-base"), store.get("otel-target"), ignore=args.ignore, **config
        )
    elif args.cmd == "diff":

        def resolve(key):
            if key.endswith(".jsonl") and Path(key).is_file():
                return load_run(key)
            return store.get(key)

        result = compare(resolve(args.base), resolve(args.target), ignore=args.ignore, **config)
    else:
        result = trends(
            store.cohort(args.base, args.case, args.limit),
            store.cohort(args.target, args.case, args.limit),
            min_samples=args.min_samples,
            **config,
        )
    result["gate"] = gate(result, args.fail_on, getattr(args, "max_total_ms", None))
    if args.format == "impact":
        print(
            json.dumps(impact(result), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        )
    elif args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        print(report(result, args.format == "markdown"))
    return int(bool(result["gate"]["failed"]))


def main(argv=None, *, startup=None):
    # A double-click or a bare command should open a useful dashboard, not a usage error.
    if argv is None:
        argv = sys.argv[1:]
    try:
        if not argv:
            catalog = Catalog()
            argv = ["serve" if catalog.rows or catalog.issues else "demo", "--port", "0"]
        return _run(parser().parse_args(argv), startup)
    except TraceError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
    except OSError as exc:
        print(f"OS_ERROR: {exc}", file=sys.stderr)
    return 2
