# Changelog

## Unreleased

- **Trustworthy trend cohorts:** `trends` now rejects a trace directory with
  invalid, incomplete or duplicate run IDs instead of dropping those files and
  producing a clean-looking P50/P95 result. The CLI and loopback API return
  `CATALOG_ISSUES`; repair the recording directory before rerunning the cohort.
- **Nested exception evidence without a lingering slow path:** Python 3.12+
  uses the interpreter's `RERAISE` event when available instead of leaving
  opcode tracing enabled after a handled cleanup exception. The fallback on
  Python 3.10–3.11 remains unchanged, and monitoring slots are released on
  errors and after `fork()`.
- **Recording-wide redaction scope:** values discovered under credential-like
  keys are masked in later nodes and propagated exception text in the same
  recording, including SDK, thread and async spans. Incomplete sampled input
  is no longer allowed to reappear through a later traceback; uncertain error
  text is omitted conservatively.
- **Unicode field-name handling:** explicit redaction keys retain non-Latin
  characters instead of collapsing unrelated business fields to the same
  normalized key.
- **Argument lifetimes:** automatic profiling avoids stale references to
  reassigned or deleted parameters and shared closure cells. A risky input
  snapshot is marked `INPUT_CAPTURE_SKIPPED`; independently captured numbers
  and timings remain usable. CPython 3.13+ can read arguments normally.
- **CPython 3.10 fallback:** when the source index finds a nested write to a
  suspended function's argument cell, run once without tracing. Report process
  time, exit status and `LIFETIME_UNCERTAIN`, not fictional function results.
  Use `--fail-on output,uncovered,skipped` to require those checks.
- **Launch fidelity:** preserve interpreter options such as `-OSm`, literal
  script arguments (including `--`) and dash-prefixed filenames in `run` and
  `watch`. Use full TraceDiff option names before the script. The native
  fallback honors an extra project root when Python allows it.
- **Bounded transfer filtering:** mask short matches as whole fields, protect
  text forwarded from unsampled calls and avoid hiding unrelated labels just
  because a numeric result has more than 128 elements.
- **Trustworthy concurrent capture:** SDK recordings reject inherited writers
  after `fork()` instead of appending child rows to the parent's JSONL. Copied
  thread/task contexts that outlive a run are discarded without inspecting
  their values. Raw trace and stdout writes handle short writes and abort
  cleanly on a stalled stream.
- **Profiler fidelity:** forked workers no longer publish duplicate reports or
  retain the parent's profiler/monitoring slot. Async cleanup, cancellation,
  generator throws and handled exceptions preserve the business exception
  instead of leaving stale error or `SUSPENDED` evidence.
- **Capture safety:** custom/lazy container subclasses are not iterated by the
  serializer; supported standard mappings remain comparable and sensitive
  string subclasses are redacted without calling application overrides.

## 0.4.0

- Run a local executable with `exec -- PROGRAM [ARG ...]`. Preserve normal streams by default; record elapsed time and exit status. Opt into bounded text/JSON stdout comparison or application-reported steps. Include Node.js and Go checkout examples. Process timings identify the launcher, not the child runtime.
- Avoid preloading an analyzer dependency in place of a project-local Python module. Respect isolated/safe import paths; restore the scoped import cache and script environment even on failure. Defer creation of pending traces in `run` and `exec` until after execution. Do not attribute a previously caught exception to a subsequent normal exit.
- Include explicit logical line joins in Python source fingerprints. Both comparators use the same repeated-line matching, permutation and oversized-window policies for coverage; text ranges preserve line endings.
- Score OTLP inputs and outputs independently. Missing evidence on a paired span now blocks strict output checks even when a sibling is complete. Identify affected nodes in `gate.unverified_io`. OTLP commands with CI rules default to a terminal report. Do not infer equality from rounded JSON numbers in command output, steps or OTLP fields.
- Reject identical version labels and reused run IDs in trends. Keep the CLI, API and offline comparison defaults in sync.
- JSONL remains version 1, with optional `process` metadata, `source_format` and new `exec` collectors. Use a matching viewer. Comparing older fingerprints with `logical-v1` skips source checks automatically; recapture both sides to check edits and coverage.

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
