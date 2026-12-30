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
npx playwright install chromium
npm test
```

Tests start a separate loopback dashboard. Set `TRACEDIFF_E2E_PORT` if needed or `TRACEDIFF_CHROME` for an existing Chromium executable. Do not commit traces, local reports or browser test artifacts.

## Distribution

```bash
# From the repository root
python3 -m build
python3 scripts/portable.py
python3 dist/TraceDiff-0.1.0.pyz demo --no-open
```

The portable file serves the bundled dashboard without writing assets to disk. The wheel installs the SDK and CLI. Verify both from a clean directory. The source tree includes demo fixtures and GUI screenshots; do not replace them with non-public data.

## Review checklist

- Caller return values, exceptions and task-local context remain intact.
- Node IDs, graph edges, status precedence and sorting are deterministic.
- IO values are not included in human-readable CI reports.
- Changes work with both languages, both themes and keyboard navigation.
- New Python runtime dependencies need a compelling reason.
