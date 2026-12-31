# Contributing

Use a feature branch and synthetic test data. Keep the Python runtime dependency-free and the comparison engine pure. Put a failing test before a change in behavior. Document any format changes and preserve v1 readers or explicitly version the format.

## Local development

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest -q
ruff check tracediff tests examples scripts
ruff format --check tracediff tests examples scripts
```

On Windows activate with `.venv\Scripts\activate`. Use stock Python 3.10+ and Node 22.12+ for UI work only. From one terminal run `python3 -m tracediff demo --no-open`. In another:

```bash
cd frontend
npm ci
npm run dev
```

The Vite dev server proxies `/api` to loopback port 8765. Changes to TypeScript or CSS must include a regenerated `tracediff/static` so a fresh clone works offline.

```bash
# From frontend/
npm run format
npm run build
npm run standalone
npx playwright install chromium
npm test
```

Tests start a separate loopback dashboard. Set `TRACEDIFF_E2E_PORT` if needed or `TRACEDIFF_CHROME` for an existing Chromium executable. Do not commit traces, local reports or browser test artifacts.

## Distribution

```bash
# From the repository root
python3 -m build
python3 scripts/portable.py
python3 dist/TraceDiff-0.4.0.pyz demo --no-open
```

`npm run standalone` writes `dist/TraceDiff.html` (from the repository root). Run this before browser tests. The downloaded HTML has a separate in-browser comparator; keep public report structures and thresholds in sync with Python and test both code paths. On the upstream main branch only, Pages serves the viewer at the root and a separately packaged [public case study](docs/index-regression.md) under `/field/`. The build checks the fixed SHA-256 of the v0.4.0 public kit and its self-contained HTML. It never scans local records or executes case code. To stage both locally after building the viewer, run `python3 .github/field_pages.py /path/to/TraceDiff-0.4.0-field-kit.zip` from the repository root.

The portable file serves the bundled dashboard without writing assets to disk. The wheel installs the SDK and CLI. Verify both from a clean directory. The source tree includes demo fixtures and GUI screenshots; do not replace them with non-public data.

### Public demo data

`python3 -m scripts.steps_example` rebuilds and records the two public checkout implementations into `tracediff/demo/compute/cart-*.jsonl`. Only regeneration needs Node.js and Go. It compares native and recorded stdout, verifies the fee regression and pins IDs, labels and dates. Rebuild the standalone viewer if you deliberately regenerate the pair.

`python3 -m scripts.compute_example` regenerates both electricity traces in place, executing the public entry in a temporary directory. It stores code snippets and sample arguments. Timings will vary by system. Run it only when intentionally refreshing the bundled example, then check the diff, screenshot labels and documented metrics. The OTLP documents in `examples/otel/` are synthetic.

## Review checklist

- Caller return values, exceptions and task-local context remain intact.
- For profiler changes compare the target with native execution, including local module names. For `exec` verify stdout bytes, exit status, default privacy and a strict missing-evidence gate. See [cross-language checks](docs/verification.md).
- Keep repeated-line tie breaks and limits in sync. Run `frontend/tests/sequence.spec.ts` and compare real Python traces in the standalone viewer after changing either comparator.
- Node IDs, graph edges, status precedence and sorting are deterministic.
- IO values are not included in human-readable CI reports.
- Changes work with both languages, both themes and keyboard navigation.
- New Python runtime dependencies need a compelling reason.
