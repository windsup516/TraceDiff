# Changelog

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
