# Changelog

## 0.3.0

- Preserve declaration order in enclosing fingerprints without changing function IDs. Separate defaults, decorators, class bodies and calls. Unknown line evidence is not a miss. Skip incompatible legacy/scoped source indexes.
- Keep ordinary `self` and `cls` arguments; only omit verified method receivers.
- Record per-field `capture_gaps` and full SDK `max_chars`. Do not score truncated or masked fields as drifts; keep evidence from complete siblings. Incomplete results, including omitted generator values, no longer pass `--fail-on output,skipped` via unrelated helpers or module returns.
- Check collection settings and Python runtime metadata before scoring timing. Keep observed numbers; surface skipped relative gates in diff, suite, trends, API and both viewers.
- Add optional `--hits` to run/watch on Python 3.12+ for line presence without line counters or timers. The function profiler still uses `sys.settrace`.
- Match repeated OTLP calls using explicit identities, unique inputs and resolved parents. Ambiguous successes now have the additional `unresolved` state instead of fabricated matches. Target errors still take precedence.
- Add `diff` / `otel --format impact` for compact execution evidence without I/O values or source. Full JSON remains available.
- Make the first-N profiler I/O budget configurable with `--io --io-limit 1..128` (default 8). Compare only the visible prefix, report sampling in `impact` and avoid scoring omitted or suspended returns as JSON null.
- Treat different cases as incomparable for timing. Preserve unscored edges on unresolved OTLP calls and require stable OTLP IDs for trends. Expose skipped checks via `--fail-on skipped`, including `partial` and `skipped` suite states when not blocked.
- Keep version-1 JSONL compatible. Optional fields include `run_end.measurement`, `capture_gaps`, `profile.hit_lines`, `profile.unobservable_lines`, scope and declaration metadata. Update consumers to handle `trend=incomparable` and per-gate skips. No new runtime dependencies.

## 0.2.0

- Run ordinary Python scripts with `run` or `watch`; follow a local import edit in a fresh process with an automatically refreshed dashboard.
- Identify edited functions and lines, including unobserved changes. Add `code` and `uncovered` policies. Capture source text and sampled I/O only when requested by the profiler.
- Show self time, inclusive time, call counts, first 128 call timings, slowest invocation, optional line events, direct callers and a searchable neighborhood for large graphs.
- Compare complete OTLP/JSON trace pairs without a running collector. Include a delivery-route fixture and an executable electricity-billing example.
- Ship an offline single-file HTML viewer and a portable Python zipapp. A bare CLI command opens local data or the demo.
- Keep JSONL schema version 1. New `profile` and `source_index` node fields are optional. The regular SDK still defaults to full capture.

## 0.1.0

- Add local JSONL capture for Python calls, coroutines, manual spans and sampled ASGI requests.
- Compare DAGs, JSON and text payloads, node latency, total wall time and repeated samples.
- Add local bilingual dashboard, two-file preview, exception viewer, waterfall and report exports.
- Add configurable CI gates for individual pairs and multi-case regression suites.
- Ship a deterministic gateway demo, executable checkout regression, async example and portable CLI.
