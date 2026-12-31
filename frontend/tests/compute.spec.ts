import { test, expect, type Page } from '@playwright/test'
import { readFileSync, readdirSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { pathToFileURL } from 'node:url'
import { join, resolve } from 'node:path'
import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'

const local = pathToFileURL(resolve('../dist/TraceDiff.html')).href
const demo = (name: string) =>
  resolve('..', 'tracediff', 'demo', name.startsWith('demo-') ? 'fixtures' : 'compute', name + '.jsonl')
const edit = (page: Page, name: string) => page.locator('[data-edit="' + name + '"]')
const node = (page: Page, name: string) => page.locator('[data-node="' + name + '"]')
const output = (page: Page) =>
  page
    .locator('.detail-tabs button')
    .filter({ hasText: /输出|Output/ })
    .click()
const expectNoErrors = (page: Page) => {
  page.on('pageerror', (error) => {
    throw error
  })
}
async function exportJSON(page: Page) {
  await page.locator('.export>button').click()
  const exported = page.waitForEvent('download')
  await page.getByRole('button', { name: /^JSON/ }).click()
  const file = await exported
  return JSON.parse(readFileSync(await file.path(), 'utf8'))
}
async function upload(page: Page, a: string | Buffer, b: string | Buffer) {
  await page.getByRole('button', { name: /导入 JSONL|Open JSONL/ }).click()
  for (const [i, value] of [a, b].entries()) {
    await page
      .locator('input[type=file]')
      .nth(i)
      .setInputFiles(
        typeof value === 'string'
          ? value
          : { name: 'cost.jsonl', mimeType: 'application/json', buffer: value },
      )
  }
  await page.getByRole('button', { name: /开始对比|Compare files/ }).click()
}

test('switch from gateway to a real calculation, inspect a cold edit and follow its caller', async ({
  page,
}) => {
  expectNoErrors(page)
  await page.goto('/')
  await page.locator('.scenario').click()
  await page.locator('[data-demo="compute"]').click()
  await expect(page.locator('.edit-pill')).toHaveCount(3)
  await expect(page).toHaveURL(/demo=compute/)
  await expect(node(page, 'energy.py::usage_fee')).toContainText('×3')
  await expect(edit(page, 'night_rebate')).toContainText('未执行')
  await edit(page, 'night_rebate').click()
  await expect(page.locator('dialog')).toContainText('return kwh * 4')
  await page.keyboard.press('Escape')
  await edit(page, 'usage_fee').click()
  await expect(page.locator('.change-before')).toContainText('cents_per_kwh = 50')
  await expect(page.locator('.change-after')).toContainText('cents_per_kwh = 55')
  for (const side of ['before', 'after']) {
    await expect(page.locator('.change-' + side + ' .line-time')).toContainText(/×3.*ms/)
  }
  await expect(page.locator('.profile-lines .touched')).toContainText('55')
  await page.locator('.profile-switch button').first().click()
  await expect(page.locator('.profile-lines .touched')).toContainText('50')
  await page.locator('.caller-list button').click()
  await output(page)
  await expect(page.locator('.code-line.edits')).toContainText('12980')
  await expect(page.locator('.code-line.edits')).toContainText('14180')
  await expect(page.locator('.op')).toContainText('/output/price_cents')
  await page.keyboard.press('Escape')
  await page.getByText('耗时瀑布', { exact: true }).click()
  await expect(page.locator('.water-row').filter({ hasText: '用电费用' }).locator('i')).toHaveCount(6)
  await page.reload()
  await expect(edit(page, 'peak_wh')).toBeVisible()
})

test('offline computation: open per-call timings and export a payload-free edit report', async ({
  page,
}) => {
  expectNoErrors(page)
  await page.goto(local + '?demo=compute&lang=en')
  await edit(page, 'usage_fee').click()
  const timing = page.locator('dialog .calls')
  await timing.locator('summary').click()
  await expect(timing.locator('tbody tr')).toHaveCount(3)
  await expect(timing.locator('tbody tr').last().locator('td').first()).toHaveText('3')
  await expect(timing.locator('.costbar')).toHaveCount(6)
  await expect(timing.locator('.costbar').first()).toHaveText(/^[0-9.]+ ms$/)
  await expect(page.locator('.function-metrics').first()).toContainText(/Slowest.*#\d/)
  await output(page)
  await expect(page.locator('.code-line.edits')).toHaveCount(3)
  await expect(page.locator('.code-line.edits')).toContainText([
    /4000.*4400/,
    /5000.*5500/,
    /3000.*3300/,
  ])
  await page.keyboard.press('Escape')
  await page.locator('.export>button').click()
  const pending = page.waitForEvent('download')
  await page.getByRole('button', { name: /^Markdown/ }).click()
  const report = readFileSync(await (await pending).path(), 'utf8')
  expect(report).toContain('Self ms (B/T)')
  expect(report).toContain('not called')
  expect(report).toContain('energy.py:')
  expect(report).not.toContain('price_cents')
  expect(report).not.toContain('cents_per_kwh')
  expect(report).not.toContain('12980')
})

for (const [name, base, target] of [
  ['gateway', 'demo-v1', 'demo-v2'],
  ['compute', 'energy-v1', 'energy-v2'],
  ['cart', 'cart-node', 'cart-go'],
  ['429', 'demo-v1', 'demo-429'],
]) {
  test(
    'double-click HTML: ' + name + ' matches Python without outbound requests',
    async ({ page, request }) => {
      expectNoErrors(page)
      const reference = await (await request.get('/api/diff?base=' + base + '&target=' + target)).json()
      const calls: string[] = []
      page.on('request', (r) => {
        if (!r.url().startsWith('file:') && !r.url().startsWith('data:') && !r.url().startsWith('blob:'))
          calls.push(r.url())
      })
      await page.goto(local + '?demo=' + name + '&lang=en')
      await expect(page.locator('.node-card')).toHaveCount(reference.nodes.length)
      expect(await exportJSON(page)).toEqual(reference)
      await upload(page, demo(base), demo(target))
      await expect(page.getByText(/File preview/)).toBeVisible()
      expect(await exportJSON(page)).toEqual(reference)
      expect(calls).toEqual([])
    },
  )
}

test('offline viewer rejects duplicate JSON keys, unsafe integers and malformed profiles', async ({
  page,
}) => {
  expectNoErrors(page)
  await page.goto(local + '?lang=en')
  const text = readFileSync(demo('energy-v2'), 'utf8')
  for (const [bad, expected] of [
    [text.replace('"schema_version":1', '"schema_version":1,"schema_version":1'), 'INVALID_JSONL'],
    [text.replace('"calls":1', '"calls":100000000000000000000'), 'UNSAFE_NUMBER'],
    [text.replace('"calls":1', '"calls":0'), 'INVALID_PROFILE'],
  ]) {
    await upload(page, demo('energy-v1'), Buffer.from(bad))
    await expect(page.locator('dialog')).toContainText(expected)
    await page.keyboard.press('Escape')
  }
  await expect(node(page, 'energy.py::invoice')).toBeVisible()
})

test('a large project stays browsable; inspect a single changed step with both neighbors', async ({
  page,
}) => {
  expectNoErrors(page)
  await page.goto(local + '?lang=en')
  const trace = (id: string) => {
    const fields = { schema_version: 1, case_id: 'compute', run_id: id, version: id, status: 'ok' }
    const rows = Array.from({ length: 1500 }, (_, i) => ({
      ...fields,
      type: 'node',
      node_id: 'step-' + i,
      name: 'Step ' + i,
      parent_id: i === 0 ? null : 'step-' + (i - 1),
      input: { x: i },
      output: i === 1028 && id === 'revision' ? 44 : i,
      start_us: i * 1000,
      latency_ms: 1,
      error: null,
    }))
    return Buffer.from(
      [
        ...rows,
        {
          ...fields,
          type: 'run_end',
          duration_ms: 1500,
          node_count: rows.length,
          started_at: '2026-01-01T00:00:00Z',
        },
      ]
        .map((x) => JSON.stringify(x))
        .join('\n') + '\n',
    )
  }
  await upload(page, trace('baseline'), trace('revision'))
  await expect(page.locator('.graph-focus')).toBeVisible()
  await expect(node(page, 'step-1028')).toHaveClass(/tone-changed/)
  await expect(node(page, 'step-1027')).toBeVisible()
  await expect(node(page, 'step-1029')).toBeVisible()
  await page.getByLabel('Find node').fill('step-1369')
  await page.getByLabel('Find node').press('Enter')
  await expect(node(page, 'step-1369')).toBeVisible()
  await page.locator('.table-tools input').fill('step-1028')
  await expect(page.locator('tr[data-row]')).toHaveCount(1)
  await page.locator('tr[data-row]').click()
  await expect(page.locator('.code-line.edits')).toContainText('44')
})

test('narrow screen shows full revision labels, timings and interactive graph on demand', async ({
  page,
}) => {
  expectNoErrors(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/?demo=compute&lang=en')
  await expect(page.locator('.mobile-functions')).toBeVisible()
  await expect(page.locator('.target .pick-value strong')).toHaveText('energy-v2')
  await node(page, 'energy.py::usage_fee').click()
  await expect(page.locator('.source-panel')).toContainText('55')
  await page.keyboard.press('Escape')
  await page.locator('.mobile-functions .btn').click()
  await expect(page.locator('.topo-full .react-flow__edge')).toHaveCount(4)
  await page.keyboard.press('Escape')
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
  ).toBeTruthy()
})

test('watch re-runs a saved local import, keeps drawer open, pauses and follows latest', async ({
  page,
}) => {
  test.setTimeout(45000)
  expectNoErrors(page)
  const dir = mkdtempSync(join(tmpdir(), 'tracediff-watch-'))
  const entry = join(dir, 'entry.py'),
    lib = join(dir, 'price.py')
  writeFileSync(entry, 'from price import price\nprint(price(7))\n')
  const write = (rate: number) => writeFileSync(lib, 'def price(x):\n    return x * ' + rate + '\n')
  write(4)
  const child = spawn(
    process.env.PYTHON || 'python3',
    [
      '-m',
      'tracediff',
      'watch',
      '--port',
      '0',
      '--no-open',
      '--dir',
      join(dir, 'data'),
      '--source',
      '--io',
      '--lines',
      entry,
    ],
    { cwd: resolve('..'), stdio: ['ignore', 'pipe', 'inherit'] },
  )
  try {
    const lines = createInterface({ input: child.stdout })
    let url = ''
    for await (const line of lines) {
      if (line.startsWith('http://127.0.0.1:')) {
        url = line
        break
      }
    }
    expect(url).toMatch(/^http:/)
    child.stdout.resume()
    await page.goto(url + '?lang=en')
    await expect(page.locator('.run-status')).toContainText('Baseline recorded')
    await node(page, 'price.py::price').click()
    await expect(page.locator('.profile-lines')).toContainText('return x * 4')
    write(6)
    await expect(page.locator('dialog .change-after')).toContainText('return x * 6', { timeout: 12_000 })
    await output(page)
    await expect(page.locator('.code-line.edits')).toContainText('42')
    await page.keyboard.press('Escape')
    await page.getByText('Pause updates', { exact: true }).click()
    write(9)
    await expect
      .poll(async () => (await (await page.request.get(url + 'api/health')).json()).watch.revision, {
        timeout: 12_000,
      })
      .toBe(3)
    await expect(page.locator('.run-status')).toContainText('#2')
    await page.getByText('Follow latest', { exact: true }).click()
    await expect(page.locator('.run-status')).toContainText('#3')
    await edit(page, 'price').click()
    await expect(page.locator('dialog .change-after')).toContainText('return x * 9')
    await expect(page.locator('dialog .change-before')).toContainText('return x * 6')
  } finally {
    if (child.exitCode === null && child.signalCode === null) {
      const finished = once(child, 'close')
      child.kill('SIGTERM')
      await finished
    }
    rmSync(dir, { recursive: true, force: true })
  }
})

test('different capture modes: timing is unscored, business changes remain visible on and offline', async ({
  page,
}) => {
  expectNoErrors(page)
  const sample = (lines: boolean, stamp = true) => {
    const id = lines ? 'line' : 'function'
    const ms = lines ? 200 : 10
    const identity = { schema_version: 1, case_id: 'checkout', version: id, run_id: id, status: 'ok' }
    const measurement = {
      collector: 'settrace',
      lines,
      io: true,
      implementation: 'cpython',
      python: '3.12.3',
      platform: 'linux',
      machine: 'arm64',
    }
    return Buffer.from(
      [
        {
          ...identity,
          type: 'node',
          node_id: 'fee',
          name: 'fee',
          input: 100,
          output: lines ? 600 : 0,
          error: null,
          parent_id: null,
          start_us: 0,
          latency_ms: ms,
        },
        {
          ...identity,
          type: 'run_end',
          started_at: '2026-01-01T00:00:00Z',
          duration_ms: ms,
          node_count: 1,
          ...(stamp ? { measurement } : {}),
        },
      ]
        .map((x) => JSON.stringify(x))
        .join('\n') + '\n',
    )
  }
  const results = []
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    await upload(page, sample(false), sample(true))
    await expect(page.locator('.notice.warning')).toContainText('Capture modes differ')
    await expect(page.locator('.capture-pair')).toContainText(
      'functions + I/O cpython 3.12.3 linux arm64 → --lines',
    )
    await expect(page.locator('.wall-time .delta')).toContainText('Not comparable')
    await expect(node(page, 'fee')).toContainText('IO drift')
    await expect(node(page, 'fee')).not.toContainText('1900%')
    const d = await exportJSON(page)
    expect(d.summary).toMatchObject({
      latency_regressions: 0,
      output_drifts: 1,
      trend: 'incomparable',
      delta_pct: 1900,
    })
    results.push(d)
  }
  expect(results[1]).toEqual(results[0])
  await upload(page, sample(false, false), sample(true))
  await expect(page.locator('.notice.warning')).toContainText('Missing measurement')
  await upload(
    page,
    sample(false),
    Buffer.from(sample(true).toString().replace('"lines":true', '"lines":1')),
  )
  await expect(page.locator('dialog')).toContainText('INVALID_MEASUREMENT')
})

test('hit-only evidence: identical online and offline reports, no synthetic line costs', async ({
  page,
}) => {
  expectNoErrors(page)
  const sample = (name: string) =>
    Buffer.from(
      readFileSync(demo(name), 'utf8')
        .trim()
        .split('\n')
        .map((text) => {
          const row = JSON.parse(text)
          if (row.profile) {
            row.profile.hit_lines = row.profile.line_metrics.map((row: number[]) => row[0])
            row.profile.line_metrics = []
          }
          if (row.type === 'run_end')
            row.measurement = { collector: 'settrace+monitoring', lines: false, io: true }
          return JSON.stringify(row)
        })
        .join('\n') + '\n',
    )
  const results = []
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    await upload(page, sample('energy-v1'), sample('energy-v2'))
    await expect(edit(page, 'usage_fee')).toBeVisible()
    await edit(page, 'usage_fee').click()
    await expect(page.locator('.change-after .line-time')).toHaveText('Hit')
    await expect(page.locator('.profile-lines')).toContainText('Presence only')
    await expect(page.locator('.profile-lines .costbar')).toHaveCount(0)
    await page.keyboard.press('Escape')
    results.push(await exportJSON(page))
  }
  expect(results[1]).toEqual(results[0])
  expect(
    results[0].code_changes.find((n: { name: string }) => n.name === 'usage_fee').hit_after,
  ).toHaveLength(1)
})

test('OTLP dashboard: unique input vs ambiguous retry in the same trace', async ({ page }) => {
  expectNoErrors(page)
  const dir = mkdtempSync(join(tmpdir(), 'tracediff-otel-'))
  const sample = (name: string, keys: string[]) => {
    const spans = keys.map((k, i) => ({
      traceId: 'a'.repeat(32),
      spanId: String(i + 1).padStart(16, '0'),
      name: 'lookup',
      startTimeUnixNano: String(1000000 * (1 + i)),
      endTimeUnixNano: String(1000000 * (2 + i)),
      attributes: [
        { key: 'tracediff.input', value: { stringValue: k } },
        { key: 'tracediff.output', value: { stringValue: 'output-' + k } },
      ],
    }))
    const path = join(dir, name + '.json')
    writeFileSync(path, JSON.stringify({ resourceSpans: [{ scopeSpans: [{ spans }] }] }))
    return path
  }
  const child = spawn(
    process.env.PYTHON || 'python3',
    [
      '-m',
      'tracediff',
      'otel',
      sample('a', ['A', 'B', 'retry', 'retry']),
      sample('b', ['retry', 'retry', 'B', 'A']),
      '--io',
      '--no-open',
      '--port',
      '0',
    ],
    { cwd: resolve('..'), stdio: ['ignore', 'pipe', 'inherit'] },
  )
  try {
    let url = ''
    for await (const line of createInterface({ input: child.stdout })) {
      if (line.startsWith('http://127.0.0.1:')) {
        url = line
        break
      }
    }
    expect(url).toMatch(/^http:/)
    child.stdout.resume()
    await page.goto(url + '?lang=en')
    await expect(page.locator('.notice.warning')).toContainText('Ambiguous calls')
    await expect(page.getByRole('button', { name: 'Trends', exact: true })).toBeDisabled()
    await expect(page.locator('.count-cell.tone-unresolved strong')).toHaveText('2')
    await expect(page.locator('.count-cell.tone-unchanged strong')).toHaveText('2')
    await node(page, 'service::lookup').click()
    await expect(page.locator('dialog')).toContainText('unique input')
    await page.keyboard.press('Escape')
    await node(page, 'service::lookup#3').click()
    await expect(page.locator('dialog')).toContainText('position only, unverified')
    await expect(page.locator('dialog')).toContainText('Positional preview only')
    await page.keyboard.press('Escape')
    await page.locator('.count-cell.tone-unresolved').click()
    await expect(page.locator('tr[data-row]')).toHaveCount(2)
    await page.setViewportSize({ width: 390, height: 844 })
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBeTruthy()
  } finally {
    if (child.exitCode === null && child.signalCode === null) {
      const closed = once(child, 'close')
      child.kill('SIGTERM')
      await closed
    }
    rmSync(dir, { recursive: true, force: true })
  }
})

test('different scenarios: suppress relative latency but keep execution evidence in both viewers', async ({
  page,
}) => {
  expectNoErrors(page)
  const sample = (name: string, id: string) =>
    Buffer.from(
      readFileSync(demo(name), 'utf8')
        .trim()
        .split('\n')
        .map((text) => {
          const row = JSON.parse(text)
          row.case_id = id
          return JSON.stringify(row)
        })
        .join('\n') + '\n',
    )
  const results = []
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    await upload(page, sample('energy-v1', 'morning'), sample('energy-v2', 'evening'))
    await expect(page.locator('.notice.warning')).toContainText('Cases differ')
    await expect(page.locator('.wall-time .delta')).toContainText('Not comparable')
    await edit(page, 'usage_fee').click()
    await page.locator('dialog .calls summary').click()
    await expect(page.locator('dialog .calls tbody tr').first()).toContainText('Not comparable')
    await page.keyboard.press('Escape')
    const report = await exportJSON(page)
    expect(report.timing_check).toEqual({ status: 'incomparable', differences: ['case_id'] })
    expect(report.summary.output_drifts).toBe(2)
    expect(report.summary.latency_regressions).toBe(0)
    results.push(report)
  }
  expect(results[0]).toEqual(results[1])
})

test('sample budgets: only the observed prefix is scored; the drawer still shows counts and raw tails', async ({
  page,
}) => {
  expectNoErrors(page)
  function batch(label: string, limit: number) {
    const identity = { schema_version: 1, version: label, case_id: 'batch', run_id: label, status: 'ok' }
    const values = Array.from({ length: limit }, (_, i) => i)
    const row = {
      ...identity,
      type: 'node',
      node_id: 'batch.py::fee',
      name: 'fee',
      input: values,
      output: values,
      error: null,
      parent_id: null,
      latency_ms: 1,
      start_us: 0,
      ...(limit < 12 ? { capture_warnings: ['SAMPLED_IO'] } : {}),
      profile: {
        file: 'batch.py',
        code_hash: 'x',
        line: 1,
        end_line: 2,
        calls: 12,
        self_ms: 1,
        mean_ms: 0.083,
        max_ms: 0.1,
        io_count: limit,
        callers: {},
        intervals: [],
        line_metrics: [],
      },
    }
    const footer = {
      ...identity,
      type: 'run_end',
      started_at: '2026-01-01T00:00:00Z',
      duration_ms: 2,
      node_count: 1,
      measurement: {
        collector: 'settrace',
        io: true,
        lines: false,
        ...(limit !== 8 ? { io_limit: limit } : {}),
      },
    }
    return Buffer.from([JSON.stringify(row), JSON.stringify(footer)].join('\n') + '\n')
  }
  const results = []
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    await upload(page, batch('short', 8), batch('extended', 12))
    await expect(page.locator('.capture-pair')).toContainText('×12')
    await node(page, 'batch.py::fee').click()
    await expect(page.locator('dialog')).toContainText('8/12 → 12/12')
    await output(page)
    await expect(page.locator('dialog')).toContainText('Only the first 8 calls')
    await expect(page.locator('.code-body')).toContainText('11')
    await expect(page.locator('.code-line.edits')).toHaveCount(0)
    await page.keyboard.press('Escape')
    const result = await exportJSON(page)
    expect(result.timing_check.differences).toEqual(['io_limit'])
    expect(result.summary.output_drifts).toBe(0)
    expect(result.nodes[0].io_diff.sample_prefix).toBe(8)
    results.push(result)
    await upload(page, batch('short', 8), batch('invalid', 129))
    await expect(page.locator('dialog')).toContainText('INVALID_MEASUREMENT')
  }
  expect(results[0]).toEqual(results[1])
})

test('a missing generator return is not a changed JSON null in either viewer', async ({ page }) => {
  expectNoErrors(page)
  const original = readFileSync(demo('energy-v1'), 'utf8')
  const omitted =
    original
      .trim()
      .split('\n')
      .map((text) => {
        const row = JSON.parse(text)
        if (row.node_id === 'energy.py::invoice') {
          row.capture_warnings = ['GENERATOR_OUTPUT_OMITTED']
          row.output = null
        }
        return JSON.stringify(row)
      })
      .join('\n') + '\n'
  const results = []
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    await upload(page, Buffer.from(original), Buffer.from(omitted))
    await node(page, 'energy.py::invoice').click()
    await output(page)
    await expect(page.locator('dialog')).toContainText('Return value unavailable')
    await expect(page.locator('.code-line.edits')).toHaveCount(0)
    await page.keyboard.press('Escape')
    const result = await exportJSON(page)
    expect(result.summary.output_drifts).toBe(0)
    results.push(result)
  }
  expect(results[1]).toEqual(results[0])
})

// Run both engines against the *same* real SDK / profiler recordings. Never
// normalize away differences in the data, only source it once per browser test.
function recordedPair(script: string) {
  const result = execFileSync(
    process.env.PYTHON || 'python3',
    [
      '-B',
      '-c',
      [
        'import json, tempfile, contextlib, io',
        'from pathlib import Path',
        'from tracediff import trace_node, trace_run',
        'from tracediff.cli import main',
        'tmp = tempfile.TemporaryDirectory()',
        'folder = Path(tmp.name)',
        'def record(side, text):',
        '    p = folder / "case.py"',
        '    p.write_text(text, encoding="utf8")',
        '    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):',
        '        assert main(["run","--dir",str(folder),"--label",side,"--io","--source","--lines",str(p)]) == 0',
        '    return next((folder / side).glob("*.jsonl")).read_text(encoding="utf8")',
        script,
        'print(json.dumps([before, after]))',
        'tmp.cleanup()',
      ].join('\n'),
    ],
    { cwd: resolve('..'), encoding: 'utf8' },
  )
  const [a, b] = JSON.parse(result)
  return [Buffer.from(a), Buffer.from(b)] as const
}

async function bothViewers(
  page: Page,
  pair: readonly [Buffer, Buffer],
  inspect: (page: Page) => Promise<void>,
) {
  expectNoErrors(page)
  const reports = []
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    await upload(page, ...pair)
    await expect(page.getByText(/File preview/)).toBeVisible()
    await inspect(page)
    reports.push(await exportJSON(page))
  }
  expect(reports[1]).toEqual(reports[0])
  return reports[0]
}

test('definition order, defaults and class-body events stay in their executing scopes', async ({
  page,
}) => {
  const pair = recordedPair(
    [
      'fn="def price(r=rate):\n    return r*10\n"',
      'config="class Config:\n    limit=5\n    def total(self, n=5): return n\nprice()\n"',
      'before=record("A","rate=5\n"+fn+"rate=6\n"+config)',
      'after=record("B","rate=5\nrate=6\n"+fn+config.replace("=5","=6"))',
    ]
      .map((s) => s.replaceAll('\n', '\\n'))
      .join('\n'),
  )
  const report = await bothViewers(page, pair, async (p) => {
    await edit(p, 'case.py').click()
    await expect(p.locator('.function-metrics').first()).toContainText('Module execution')
    await expect(p.locator('.binding-note')).toContainText('Definition · price')
    await expect(p.locator('.change-after')).not.toContainText('Not hit')
    await output(p)
    await expect(p.locator('.diff-top')).toContainText('do not provide business I/O')
    await p.keyboard.press('Escape')
    await edit(p, 'Config').click()
    await expect(p.locator('.function-metrics').first()).toContainText('Class body')
    await expect(p.locator('.binding-note')).toContainText('Definition · Config.total')
    await expect(p.locator('.change-after .line-time')).toHaveCount(2)
    await p.keyboard.press('Escape')
  })
  expect(report.summary.code_changes).toBe(2)
  expect(report.summary.output_drifts).toBe(1)
  for (const change of report.code_changes) expect(change.hit_after).toEqual(change.after_lines)
})

test('unobservable lines are not displayed as misses in a multi-line value', async ({ page }) => {
  const pair = recordedPair(
    [
      "code=\"def f():\\n    return '''first\\nold\\nlast'''\\nf()\\n\"",
      'before=record("A",code)',
      'after=record("B",code.replace("old","new"))',
    ].join('\n'),
  )
  const d = await bothViewers(page, pair, async (p) => {
    await expect(edit(p, 'f')).toContainText('Line hits unknown')
    await edit(p, 'f').click()
    await expect(p.locator('.change-after .line-time')).toHaveText('Unobservable')
    await expect(p.locator('.profile-lines .touched')).toContainText('Unobservable')
    await p.keyboard.press('Escape')
  })
  expect(d.code_changes[0].unknown_after).toEqual([3])
})

test('SDK truncation: no false positives; visible siblings and independent output still score', async ({
  page,
}) => {
  const pair = recordedPair(
    [
      'def take(budget,fee):',
      '    with trace_run(str(budget),directory=folder,max_chars=budget,strict=True) as rec:',
      '        for name,value,result in [("same",1,"z"*120), ("pay",2,{"a/b~":"x"*120,"fee":fee}), ("result","x"*120,fee)]:',
      '            with trace_node(name) as step:',
      '                step.set_input(value)',
      '                step.set_output(result)',
      '    return rec.path.read_text(encoding="utf8")',
      'before=take(64,0)',
      'after=take(256,600)',
    ].join('\n'),
  )
  const d = await bothViewers(page, pair, async (p) => {
    await expect(p.locator('.capture-pair')).toContainText(/max_chars=64.*max_chars=256/)
    await expect(node(p, 'same')).toHaveClass(/tone-unresolved/)
    await node(p, 'same').click()
    await expect(p.locator('.diff-top')).toContainText('Incomplete output')
    await expect(p.locator('.code-line.edits')).toHaveCount(0)
    await expect(p.locator('.gap-note code')).toHaveText('/output')
    await p.keyboard.press('Escape')
    await node(p, 'pay').click()
    await expect(p.locator('.gap-note code')).toHaveText('/output/a~1b~0')
    await expect(p.locator('.op code')).toHaveText('/output/fee')
    await expect(p.locator('.code-line.gap')).toContainText('a/b~')
    await expect(p.locator('.code-line.edits')).toHaveCount(1)
    await p.keyboard.press('Escape')
    await node(p, 'result').click()
    await expect(p.locator('.diff-top')).not.toContainText('Metadata only')
    await expect(p.locator('.op code')).toHaveText('/output')
    await p.locator('.detail-tabs button').filter({ hasText: 'Input' }).click()
    await expect(p.locator('.diff-top')).toContainText('Incomplete input')
    await p.keyboard.press('Escape')
  })
  expect(d.timing_check.differences).toEqual(['max_chars'])
  expect(d.summary.output_drifts).toBe(2)
  expect(d.summary.input_drifts).toBe(0)
  expect(d.diagnostics.same_input_drift).toEqual([])
})

test('a generator and its enclosing module supply no scored output', async ({ page }) => {
  const pair = recordedPair(
    [
      'before=record("A","def prices(): yield 5\\nlist(prices())\\n")',
      'after=record("B","def prices(): yield 6\\nlist(prices())\\n")',
    ].join('\n'),
  )
  const report = await bothViewers(page, pair, async (p) => {
    await node(p, 'case.py::prices').click()
    await output(p)
    await expect(p.locator('.diff-top')).toContainText('Return value unavailable')
    await p.keyboard.press('Escape')
    await node(p, 'case.py::<module>').click()
    await output(p)
    await expect(p.locator('.diff-top')).toContainText('do not provide business I/O')
    await expect(p.locator('.code-body')).toHaveCount(0)
    await p.keyboard.press('Escape')
  })
  expect(
    report.nodes.map((n: { io_diff: { output_comparable: boolean } }) => n.io_diff.output_comparable),
  ).toEqual([false, false])
})

test('both viewers reject invented capture paths, invalid scales and malformed bindings', async ({
  page,
}) => {
  const pair = recordedPair(
    [
      'before=record("A","def price(a=4): return a\\nprice()\\n")',
      'after=record("B","def price(a=5): return a\\nprice()\\n")',
    ].join('\n'),
  )
  for (const url of ['/?lang=en', local + '?lang=en']) {
    await page.goto(url)
    for (const expected of [
      'INVALID_CAPTURE_GAPS',
      'INVALID_MEASUREMENT',
      'INVALID_SOURCE',
      'INVALID_PROFILE',
    ]) {
      const rows = pair[1]
        .toString()
        .trim()
        .split('\n')
        .map((x) => JSON.parse(x))
      if (expected === 'INVALID_CAPTURE_GAPS') rows[1].capture_gaps = { output: ['/missing'] }
      if (expected === 'INVALID_MEASUREMENT') rows.at(-1).measurement.max_chars = 63
      if (expected === 'INVALID_SOURCE') rows[0].source_index[0].bindings = [[1, 'not-a-phase', 'x']]
      if (expected === 'INVALID_PROFILE') rows[0].profile.scope = 'unknown'
      await upload(page, pair[0], Buffer.from(rows.map((x) => JSON.stringify(x)).join('\n') + '\n'))
      await expect(page.locator('dialog')).toContainText(expected)
      await page.keyboard.press('Escape')
    }
  }
})

test('Unicode line breaks use the same ranges in the report and text drawer', async ({ page }) => {
  const pair = recordedPair(
    [
      'def sample(side, value):',
      '    with trace_run(side, case_id="text", directory=folder, strict=True) as run:',
      '        with trace_node("Text", node_id="text") as span: span.set_output(value)',
      '    return run.path.read_text(encoding="utf8")',
      'before = sample("A", "first" + chr(0x2028) + "old" + chr(0x85) + "last")',
      'after = sample("B", "first" + chr(0x2028) + "new" + chr(0x85) + "last")',
    ].join('\n'),
  )
  const result = await bothViewers(page, pair, async (p) => {
    await node(p, 'text').click()
    await output(p)
    await expect(p.locator('.code-body .code-line')).toHaveCount(3)
    await expect(p.locator('.code-line.edits .left code')).toHaveText('old')
    await expect(p.locator('.code-line.edits .right code')).toHaveText('new')
    await p.keyboard.press('Escape')
  })
  expect(result.nodes[0].io_diff.output_ops[0].lines[1].op).toBe('replace')
})

test('repeated lines use the same changed and hit lines in both viewers', async ({ page }) => {
  const pair = recordedPair(
    [
      'a = "def f(x):\\n    n=0\\n    if x:\\n        n+=1\\n    if x:\\n        n+=2\\n    return n\\nf(False)\\n"',
      'before = record("A",a)',
      'after = record("B",a.replace("if x:", "if not x:", 1).replace("+=2", "+=1"))',
    ].join('\n'),
  )
  const d = await bothViewers(page, pair, async (p) => {
    await edit(p, 'f').click()
    await expect(p.locator('.change-after')).not.toContainText('Not hit')
    await p.keyboard.press('Escape')
  })
  expect(d.code_changes[0].after_lines).toEqual([3, 4])
  expect(d.code_changes[0].hit_after).toEqual([3, 4])
})

for (const mode of ['steps', 'stdout']) {
  test('process and step visibility in server + portable HTML: ' + mode, async ({ page }) => {
    const dir = mkdtempSync(join(tmpdir(), 'tracediff-exec-'))
    function run(label: string) {
      const options = mode === 'steps' ? ['--steps', '--io'] : ['--stdout', 'json']
      const argv = [
        '-m',
        'tracediff',
        'exec',
        '--dir',
        dir,
        '--label',
        label,
        '--case',
        'checkout',
        ...options,
        '--',
        process.execPath,
        'examples/steps/checkout.mjs',
        label,
      ]
      const child = execFileSync(process.env.PYTHON || 'python3', argv, {
        cwd: resolve('..'),
        stdio: 'pipe',
      })
      expect(JSON.parse(child.toString())).toEqual({ total_cents: label === 'baseline' ? 10000 : 10600 })
      return readFileSync(join(dir, label, readdirSync(join(dir, label))[0]))
    }
    try {
      const report = await bothViewers(page, [run('baseline'), run('candidate')], async (p) => {
        await node(p, 'process').click()
        await expect(p.locator('dialog')).toContainText('Exit code 0 → 0')
        if (mode === 'steps') {
          await expect(p.locator('.diff-top')).toContainText('Timing and exit code only')
          await p.keyboard.press('Escape')
          await node(p, 'shipping').click()
          await expect(p.locator('.op code')).toHaveText('/output/fee_cents')
        } else {
          await expect(p.locator('.op code')).toHaveText('/output/total_cents')
          await p.locator('.detail-tabs button').filter({ hasText: 'Input' }).click()
          await expect(p.locator('.diff-top')).toContainText('does not record arguments or stdin')
        }
        await p.keyboard.press('Escape')
      })
      expect(report.timing_check.status).toBe('unverified')
      expect(report.summary.output_drifts).toBe(mode === 'steps' ? 2 : 1)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })
}

test('older fingerprints suppress only code verdicts, not a proven change in output', async ({
  page,
}) => {
  const pair = recordedPair(
    [
      'a = record("A", "def f(): return 15\\nf()\\n")',
      'rows = [json.loads(line) for line in a.splitlines()]',
      'rows[0].pop("source_format", None)',
      'before = "".join(json.dumps(row)+"\\n" for row in rows)',
      'after = record("B", "def f(): return 10\\nf()\\n")',
    ].join('\n'),
  )
  const d = await bothViewers(page, pair, async (p) => {
    await expect(p.locator('.notice.warning')).toContainText('Source index formats differ')
  })
  expect(d.code_changes).toEqual([])
  expect(d.summary.output_drifts).toBe(1)
  expect(d.nodes.some((n: { reasons: string[] }) => n.reasons.includes('code_changed'))).toBe(false)
})

test('supplementary characters in step IDs and JSON pointers sort by Unicode code point', async ({
  page,
}) => {
  const pair = recordedPair(
    [
      'def record_values(side, val):',
      '    with trace_run(side, case_id="unicode", directory=folder, strict=True) as run:',
      '        for name in ("\\U00020000", "\\uff21"):',
      '            with trace_node(name, node_id=name) as span:',
      '                span.set_input({"value":100})',
      '                span.set_output({"\\U00020000": val, "\\uff21": val})',
      '    return run.path.read_text(encoding="utf8")',
      'before = record_values("A", 0)',
      'after = record_values("B", 600)',
    ].join('\n'),
  )
  const d = await bothViewers(page, pair, async (p) => {
    await expect(p.locator('.node-card')).toHaveCount(2)
  })
  expect(d.nodes[0].node_id).toBe('\uff21')
  expect(d.nodes[0].io_diff.output_ops[0].path).toBe('/\uff21')
})
