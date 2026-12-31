import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { sourceEdits, textChanges } from '../src/sequence'

test('source and text ranges agree with Python on duplicate-heavy, reordered and bounded inputs', () => {
  // Fixed seed, no network, no dependence on a running application service.
  let seed = 97
  function word() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0
    return 'abcd'[seed >>> 30]
  }
  const generate = (n: number) => Array.from({ length: n }, word).join('')
  const cases = [
    ['', ''],
    ['', 'ab'],
    ['aa', ''],
    ['aaabb', 'bbaaa'],
    ['abcba', 'bcbac'],
    ['x'.repeat(210) + 'ab' + 'x'.repeat(240), 'x'.repeat(210) + 'bc' + 'x'.repeat(240)],
    ['a'.repeat(1600) + 'x', 'a'.repeat(1600) + 'z'],
    ['x' + 'a'.repeat(1001) + 'x', 'y' + 'a'.repeat(1001) + 'z'],
    ['a'.repeat(1001), 'z'.repeat(1001)],
    ...Array.from({ length: 512 }, (_, i) => [generate(i % 38), generate((i * 7) % 41)]),
  ]
  const texts = [
    ...cases.map(([x, y]) => [[...x].join('\n'), [...y].join('\n')]),
    ['a\r\nb\r\nc', 'a\r\nb\r\n'],
    ['α\u2028β\u2029γ\u0085', 'α\u2028γ\u0085'],
    ['a\fb\r\v\u001c', 'a\rb\u001d\u001e'],
  ]
  // Do not pipe a large input and a larger result through a synchronous
  // child simultaneously. Use Playwright's per-test scratch directory.
  const inputFile = test.info().outputPath('sequences.json')
  writeFileSync(inputFile, JSON.stringify([cases, texts]))
  const expected = JSON.parse(
    execFileSync(
      process.env.PYTHON || 'python3',
      [
        '-c',
        [
          'import sys, json',
          'from tracediff.engine.source_diff import _edits',
          'from tracediff.engine.io_diff import _lines',
          'with open(sys.argv[1], encoding="utf-8") as fp: cases, texts = json.load(fp)',
          'def lines(x): return [[i+1,k] for i,k in enumerate(x)]',
          'def check(x,y):',
          '    a,b,limited=_edits(lines(x),lines(y))',
          '    return dict(before=a,after=b,limited=limited)',
          'print(json.dumps([[check(*c) for c in cases],[_lines(*t) for t in texts]]))',
        ].join('\n'),
        inputFile,
      ],
      {
        cwd: resolve('..'),
        encoding: 'utf8',
        timeout: 10_000,
        maxBuffer: 8 * 1024 * 1024,
      },
    ),
  )
  const lines = (s: string) => Array.from(s, (k, i): [number, string] => [i + 1, k])
  for (const [i, [x, y]] of cases.entries())
    expect(sourceEdits(lines(x), lines(y)), 'source case ' + i).toEqual(expected[0][i])
  for (const [i, [x, y]] of texts.entries())
    expect(textChanges(x, y), 'text case ' + i).toEqual(expected[1][i])
})

test('offline cohort lookup rejects self-comparison as the Python API does', async () => {
  Object.assign(globalThis, {
    __TRACEDIFF_SAMPLES__: [
      ...['v1', 'v2', 'alias'].flatMap((version) =>
        [1, 2].map((i) => ({
          meta: {
            version,
            case_id: 'only',
            started_at: '2026-11-03T00:00:0' + i + 'Z',
            run_id: (version === 'alias' ? 'v1' : version) + i,
            duration_ms: 100,
            status: 'ok',
          },
          nodes: [],
        })),
      ),
    ],
  })
  const { localRequest } = await import('../src/standalone')
  const prefix = '/api/trends?case=only&base=v1&target='
  expect(() => localRequest(prefix + 'v1&limit=20')).toThrow('SAME_VERSION')
  expect(() => localRequest(prefix + 'v1')).toThrow('SAME_VERSION')
  expect(() => localRequest(prefix + 'alias')).toThrow('DUPLICATE_RUN_ID')
  expect(() => localRequest(prefix + 'v2&limit=201')).toThrow('INVALID_LIMIT')
  expect(() => localRequest(prefix + 'v2&min_samples=1')).toThrow('INVALID_MIN_SAMPLES')
  expect(localRequest(prefix + 'v2')).toMatchObject({ overall: { signal: 'insufficient' } })
  expect(localRequest(prefix + 'v2&min_samples=2')).toMatchObject({ overall: { signal: 'stable' } })
})
