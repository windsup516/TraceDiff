import { test, expect, type Page } from '@playwright/test'
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { pathToFileURL } from 'node:url'
import { join, resolve } from 'node:path'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'

const local = pathToFileURL(resolve('../dist/TraceDiff.html')).href
const demo = (name: string) =>
  resolve('..', 'tracediff', 'demo', name.startsWith('energy') ? 'compute' : 'fixtures', name + '.jsonl')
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
