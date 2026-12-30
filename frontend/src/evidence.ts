import type { CodeEdit, Field, RawNode } from './types'

export function executionScope(n?: RawNode | null) {
  if (!n?.profile) return undefined
  return n.profile.scope ?? (n.node_id === n.profile.file + '::<module>' ? 'module' : 'function')
}

export const frameOnly = (n: RawNode | null) => {
  const scope = executionScope(n)
  return scope === 'class' || scope === 'module'
}

export const missingReturn = (n: RawNode | null) =>
  !!n?.capture_warnings?.some((w) => w === 'GENERATOR_OUTPUT_OMITTED' || w === 'SUSPENDED')

// Relative JSON Pointers. These are exact paths, never ignore-pattern wildcards.
export function captureGaps(n: RawNode, field: Field, multi: boolean, prefix?: number): string[] {
  if (!n.capture_gaps) {
    const lossy = ['TRUNCATED', 'CYCLE', 'NON_STRING_KEY', 'UNSUPPORTED_TYPE', 'REDACTED']
    return n.capture_warnings?.some((w) => lossy.includes(w)) ? [''] : []
  }
  const paths = n.capture_gaps[field] ?? []
  if (multi && n.profile?.io_count === 1) return paths.map((p) => '/0' + p)
  if (multi && prefix && Array.isArray(n[field]))
    return paths.filter((p) => !p || Number(p.split('/', 2)[1]) < prefix)
  return paths
}

export function missedLines(edit: CodeEdit) {
  if (!edit.hit_after || !edit.executed_after) return []
  const other = new Set([...edit.hit_after, ...(edit.unknown_after ?? [])])
  return edit.after_lines.filter((x) => !other.has(x))
}
