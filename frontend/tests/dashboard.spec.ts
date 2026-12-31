import { test, expect, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const file = (name: string) => resolve('..', 'tracediff', 'demo', 'fixtures', name + '.jsonl')
const card = (page: Page, id: string) => page.locator('[data-node="' + id + '"]')
const b = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

test.beforeEach(async ({ page }) => {
  page.on('pageerror', (e) => {
    throw e
  })
  await page.goto('/')
  await expect(card(page, 'model')).toBeVisible()
})

test('offline launch, directed edges, p95 and waterfall', async ({ page }) => {
  await expect(page.locator('.node-card')).toHaveCount(5)
  await expect(page.locator('.react-flow__edge')).toHaveCount(5)
  await expect(card(page, 'gateway')).toHaveClass(/tone-added/)
  await expect(card(page, 'router')).toContainText('+60%')
  await expect(page.locator('.wall-value')).toContainText('+12%')
  await page.getByText('耗时瀑布', { exact: true }).click()
  await expect(page.locator('.track i')).toHaveCount(9)
  await b(page, '趋势分析').click()
  await expect(page.locator('.signal-regression')).toHaveCount(1)
  await expect(page.locator('.trends')).toContainText('+54.55%')
  expect(
    await page.evaluate(() =>
      performance
        .getEntriesByType('resource')
        .map((r) => r.name)
        .every((x) => x.startsWith(location.origin)),
    ),
  ).toBeTruthy()
})

test('IO drift, field ignore and recovery', async ({ page }) => {
  await card(page, 'model').click()
  await expect(page.locator('dialog')).toContainText('model-small')
  await expect(page.locator('.code-line.edits')).toHaveCount(2)
  await page.locator('.op button').first().click()
  await expect(page.locator('.code-line.edits')).toHaveCount(1)
  await page.locator('.op button').first().click()
  await expect(page.locator('.code-line.edits')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(card(page, 'model')).toHaveClass(/tone-unchanged/)
  await page.locator('.rules').click()
  await b(page, '恢复默认').click()
  await b(page, '应用规则').click()
  await expect(card(page, 'model')).toHaveClass(/tone-changed/)
})

test('cross-language example opens from the demo menu without a local toolchain', async ({ page }) => {
  await page.locator('.scenario').click()
  await page.locator('[data-demo="cart"]').click()
  await expect(page.locator('h1')).toContainText('跨语言订单计算')
  await expect(page.locator('.node-card')).toHaveCount(3)
  await expect(page.locator('.react-flow__edge')).toHaveCount(2)
  await expect(page.locator('.command-note')).toContainText('包含进程启动')
  await expect(card(page, 'shipping')).toContainText('运费计算')
  await card(page, 'shipping').click()
  await expect(page.locator('.op code')).toHaveText('/output/fee_cents')
  await expect(page.locator('.code-line.edits')).toContainText('600')
  await page.keyboard.press('Escape')
  await page.reload()
  await expect(card(page, 'invoice')).toBeVisible()
  await b(page, '趋势分析').click()
  await expect(page.getByText(/内置跨语言订单实测，每种实现仅运行一次/)).toBeVisible()
})

test('429, removed path, error stack, graph modes', async ({ page }) => {
  await page.locator('.scenario').click()
  await page.locator('.demo-menu .popup button').last().click()
  await expect(card(page, 'gateway')).toHaveClass(/tone-error/)
  await expect(page.locator('.tone-removed.node-card')).toHaveCount(2)
  await card(page, 'gateway').click()
  await expect(page.locator('dialog pre')).toContainText('429 Too Many Requests')
  await page.keyboard.press('Escape')
  await b(page, '基准').click()
  await expect(page.locator('.node-card')).toHaveCount(4)
  await expect(card(page, 'gateway')).toHaveCount(0)
  await b(page, '目标').click()
  await expect(card(page, 'fallback')).toBeVisible()
  await b(page, '合并').click()
  await b(page, '仅看变更').click()
  await expect(page.locator('.node-card')).toHaveCount(5)
  await b(page, '全屏').click()
  await expect(page.locator('.topo-full')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('.topo-full')).toHaveCount(0)
})

test('reverse direction, search a run, adjust exact threshold', async ({ page }) => {
  await b(page, '交换对比方向').click()
  await expect(card(page, 'gateway')).toHaveClass(/tone-removed/)
  await b(page, '交换对比方向').click()
  await page.locator('.rules').click()
  await page.locator('dialog input').first().fill('60')
  await b(page, '应用规则').click()
  await expect(page.locator('[data-row=router]')).not.toContainText('耗时回退')
  await b(page, '目标版本').click()
  await page.locator('.target .searchbox input').fill('demo-429')
  await page.locator('.runs button').first().click()
  await expect(card(page, 'gateway')).toHaveClass(/tone-error/)
})

test('open a local pair and export payload-free report', async ({ page }) => {
  await b(page, '导入 JSONL').click()
  await page.locator('input[type=file]').first().setInputFiles(file('demo-v1'))
  await page.locator('input[type=file]').last().setInputFiles(file('demo-429'))
  await b(page, '开始对比').click()
  await expect(card(page, 'gateway')).toHaveClass(/tone-error/)
  await page.locator('.export>button').click()
  const downloaded = page.waitForEvent('download')
  await page.getByRole('button', { name: /^Markdown/ }).click()
  const download = await downloaded
  const md = readFileSync(await download.path(), 'utf8')
  expect(md).toContain('gateway')
  expect(md).not.toContain('gateway.py')
  await b(page, '退出预览').click()
  await expect(card(page, 'gateway')).toHaveClass(/tone-added/)
})

test('invalid preview keeps the current comparison intact', async ({ page }) => {
  await b(page, '导入 JSONL').click()
  await page.locator('input[type=file]').first().setInputFiles(file('demo-v1'))
  await page
    .locator('input[type=file]')
    .last()
    .setInputFiles({ name: 'invalid.jsonl', mimeType: 'application/json', buffer: Buffer.from('{bad') })
  await b(page, '开始对比').click()
  await expect(page.locator('dialog')).toContainText('INVALID_JSONL')
  await page.keyboard.press('Escape')
  await expect(card(page, 'gateway')).toHaveClass(/tone-added/)
})

test('status counts filter table and let users reset', async ({ page }) => {
  await page.locator('.count-cell.tone-changed').click()
  await expect(page.locator('tr[data-row]')).toHaveCount(2)
  await page.locator('.table-tools input').fill('model')
  await expect(page.locator('tr[data-row]')).toHaveCount(1)
  await page.locator('tr[data-row]').click()
  await expect(page.locator('dialog')).toContainText('/output/provider')
})

test('sensible lead, opens exact tab on a single click', async ({ page }) => {
  await page.locator('[data-inspect="model"]').click()
  await expect(page.locator('dialog .op')).toHaveCount(2)
})

test('en / light / narrow viewport and keyboard', async ({ page }) => {
  await b(page, 'English').click()
  await b(page, 'Light mode').click()
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.locator('.graph-wrap')).toBeVisible()
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
  ).toBeTruthy()
  await card(page, 'router').click()
  await expect(page.locator('dialog')).toContainText('Route request')
  await page.keyboard.press('Escape')
  await expect(page.locator('dialog')).toHaveCount(0)
})
