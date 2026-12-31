/**
 * The same contiguous-block rule as Python's SequenceMatcher(autojunk=False).
 * Maximise length; ties prefer the earliest base start, then earliest target
 * start. Do not trim a common prefix first: that can change the winning block.
 */
import type { Op, SourceSymbol } from './types'

type Hunk = NonNullable<Op['lines']>[number]
type Lines = SourceSymbol['lines']
const budget = 1_000_000

function opcodes(a: string[], b: string[]): Hunk[] {
  const positions = new Map<string, number[]>()
  b.forEach((key, j) => {
    if (!positions.has(key)) positions.set(key, [])
    positions.get(key)!.push(j)
  })
  const pending = [[0, a.length, 0, b.length]]
  const blocks: number[][] = []
  while (pending.length) {
    const [lo, hi, start, end] = pending.pop()!
    let x = lo,
      y = start,
      longest = 0
    let lengths = new Map<number, number>()
    for (let i = lo; i < hi; i++) {
      const next = new Map<number, number>()
      for (const j of positions.get(a[i]) ?? []) {
        if (j < start) continue
        if (j >= end) break
        const len = (lengths.get(j - 1) ?? 0) + 1
        next.set(j, len)
        if (len > longest) {
          longest = len
          x = i + 1 - len
          y = j + 1 - len
        }
      }
      lengths = next
    }
    if (!longest) continue
    blocks.push([x, y, longest])
    if (lo < x && start < y) pending.push([lo, x, start, y])
    if (x + longest < hi && y + longest < end) pending.push([x + longest, hi, y + longest, end])
  }
  blocks.sort((x, y) => x[0] - y[0])
  blocks.push([a.length, b.length, 0])
  const result: Hunk[] = []
  let i = 0,
    j = 0
  for (const [x, y, n] of blocks) {
    if (x > i || y > j)
      result.push({
        op: x === i ? 'insert' : y === j ? 'delete' : 'replace',
        base: [i, x],
        target: [j, y],
      })
    if (n) {
      const last = result.at(-1)
      if (last?.op === 'equal') {
        last.base[1] += n
        last.target[1] += n
      } else result.push({ op: 'equal', base: [x, x + n], target: [y, y + n] })
    }
    i = x + n
    j = y + n
  }
  return result
}

// Python str.splitlines(keepends=True), including CRLF and Unicode separators.
export function splitLines(text: string) {
  const lines: string[] = []
  let start = 0
  for (const br of text.matchAll(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/g)) {
    const end = br.index + br[0].length
    lines.push(text.slice(start, end))
    start = end
  }
  if (start < text.length) lines.push(text.slice(start))
  return lines
}

export function textChanges(a: string, b: string): Hunk[] {
  const left = splitLines(a),
    right = splitLines(b)
  return left.length * right.length > budget
    ? [{ op: 'replace', base: [0, left.length], target: [0, right.length] }]
    : opcodes(left, right)
}

// See engine/source_diff.py. A pure permutation reports every moved slot.
// Huge edits retain exact common ends; do not infer misses inside a coarse block.
export function sourceEdits(l: Lines, r: Lines) {
  const old = l.map((x) => x[1]),
    fresh = r.map((x) => x[1])
  const before: Lines = [],
    after: Lines = []
  if (l.length === r.length) {
    const counts = new Map<string, number>()
    for (const k of old) counts.set(k, (counts.get(k) ?? 0) + 1)
    for (const k of fresh) counts.set(k, (counts.get(k) ?? 0) - 1)
    if ([...counts.values()].every((x) => !x)) {
      for (let i = 0; i < l.length; i++)
        if (old[i] !== fresh[i]) {
          before.push(l[i])
          after.push(r[i])
        }
      return { before, after, limited: false }
    }
  }
  let start = 0,
    x = l.length,
    y = r.length
  if (x * y > budget) {
    while (start < x && start < y && old[start] === fresh[start]) start++
    while (x > start && y > start && old[x - 1] === fresh[y - 1]) {
      x--
      y--
    }
  }
  const a = old.slice(start, x),
    b = fresh.slice(start, y)
  if (!a.length || !b.length || a.length * b.length > budget) {
    const seen = new Set(a)
    return { before: l.slice(start, x), after: r.slice(start, y), limited: b.some((v) => seen.has(v)) }
  }
  for (const { op, base, target } of opcodes(a, b)) {
    if (op === 'equal') continue
    for (let i = base[0]; i < base[1]; i++) before.push(l[start + i])
    for (let i = target[0]; i < target[1]; i++) after.push(r[start + i])
  }
  return { before, after, limited: false }
}
