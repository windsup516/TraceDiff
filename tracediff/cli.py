"""TraceDiff command line. Exit: 0 success, 1 policy failure, 2 usage/data error."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import TraceError, __version__, compare, load_run, trends
from .report import gate, report
from .storage.repository import Catalog
from .suite import DEFAULT_SUITE_GATE, format_suite, suite


def parser():
    root = argparse.ArgumentParser(
        prog="tracediff", description="Compare local agent and backend traces"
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
        ("diff", "Compare run IDs or JSONL paths"),
        (
            "suite",
            "Check the latest matching run per case; fail on missing,error,output,warning by default",
        ),
        ("trends", "Compare repeated runs of two versions for one case"),
    ):
        p = subs.add_parser(cmd, help=help_text)
        sources = p.add_mutually_exclusive_group()
        sources.add_argument("--demo", action="store_true", help="Use synthetic runs in memory")
        sources.add_argument("--dir", help="Directory of collected traces")
        p.add_argument(
            "--format",
            choices=["text", "json"] + ([] if cmd == "list" else ["markdown"]),
            default="text",
        )
        if cmd == "list":
            continue
        p.add_argument("base", help="Version" if cmd != "diff" else "Run ID or path")
        p.add_argument("target", help="Version" if cmd != "diff" else "Run ID or path")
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
                "regression,watch,insufficient,error"
                if cmd == "trends"
                else "error,latency,total,input,output,removed,topology,warning"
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
    v = subs.add_parser("validate", help="Check one or more JSONL files")
    v.add_argument("paths", nargs="+")
    return root


def _run(args):
    if args.cmd in ("serve", "demo"):
        from .server import serve

        serve(
            directory=getattr(args, "dir", None),
            demo=args.cmd == "demo",
            port=args.port,
            open_browser=not args.no_open,
        )
        return 0
    if args.cmd == "validate":
        for path in args.paths:
            r = load_run(path)
            print(f"OK  {r['meta']['run_id']}  {len(r['nodes'])} nodes")
        return 0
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
    if args.cmd == "diff":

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
    if args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        print(report(result, args.format == "markdown"))
    return int(bool(result["gate"]["failed"]))


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return _run(args)
    except TraceError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
    except OSError as exc:
        print(f"OS_ERROR: {exc}", file=sys.stderr)
    return 2
