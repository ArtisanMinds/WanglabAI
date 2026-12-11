// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import { readWorkspaceEdits, rememberWorkspaceEdit } from '../src/client/workspace-edits.ts'
afterEach(() => localStorage.clear())
describe('saved workspace comparisons', () => {
  it('keeps successful edits in the owning account and conversation', () => {
    rememberWorkspaceEdit('account-a:chat-a', 'nested/a.txt', 'before\n', 'after\n')
    expect(readWorkspaceEdits('account-a:chat-a')[0]?.diffs?.[0]).toEqual({ path: 'nested/a.txt', oldText: 'before\n', newText: 'after\n' })
    expect(readWorkspaceEdits('account-b:chat-a')).toEqual([])
    expect(readWorkspaceEdits('account-a:chat-b')).toEqual([])
    rememberWorkspaceEdit('account-a:chat-a', 'nested/a.txt', 'after\n', 'after\n')
    expect(readWorkspaceEdits('account-a:chat-a')).toHaveLength(1)
  })
  it('bounds comparisons without retaining oversized file contents', () => {
    for (let n = 0; n < 25; n++) rememberWorkspaceEdit('a', `${n}.txt`, 'old', 'x'.repeat(60_000))
    const rows = readWorkspaceEdits('a')
    expect(rows.length).toBeLessThanOrEqual(20)
    expect(new TextEncoder().encode(localStorage.getItem('a')!).byteLength).toBeLessThanOrEqual(256 * 1024)
    rememberWorkspaceEdit('a', 'large.txt', 'old', 'x'.repeat(70_000))
    expect(readWorkspaceEdits('a')[0]?.path).toBe('large.txt')
    expect(readWorkspaceEdits('a')[0]?.diffs).toBeUndefined()
    expect(readWorkspaceEdits('a')[0]?.previewOmission).toBe('size-limit')
  })
  it('retains a small edit to a large file as DSH contextual hunks', () => {
    const lines = Array.from({ length: 6000 }, (_, index) => `unchanged_${index} = "workspace source"`)
    lines[3000] = 'colour = "red"'
    const before = lines.join('\n')
    lines[3000] = 'colour = "tan"'
    rememberWorkspaceEdit('large-file', 'draw_cat.py', before, lines.join('\n'))
    const entry = readWorkspaceEdits('large-file')[0]!
    expect(entry.previewOmission).toBeUndefined()
    expect(entry.diffs).toHaveLength(1)
    expect(entry.diffs?.[0]?.oldText).toContain('colour = "red"')
    expect(entry.diffs?.[0]?.newText).toContain('colour = "tan"')
    expect(entry.diffs?.[0]?.oldText).toContain('unchanged_2997')
    expect(entry.diffs?.[0]?.newText).toContain('unchanged_3003')
    expect(JSON.stringify(entry)).not.toContain('unchanged_0 =')
    expect(new TextEncoder().encode(JSON.stringify(entry)).byteLength).toBeLessThan(2000)
  })
  it('keeps separated edits as separate contextual hunks and accounts for UTF-8 bytes', () => {
    const lines = Array.from({ length: 2000 }, (_, index) => `第${index}行：内容保持不变`)
    const before = lines.join('\n')
    lines[100] = '第100行：修改一'
    lines[1500] = '第1500行：修改二'
    rememberWorkspaceEdit('unicode', '说明.md', before, lines.join('\n'))
    const entry = readWorkspaceEdits('unicode')[0]!
    expect(entry.diffs).toHaveLength(2)
    expect(entry.diffs?.[0]?.newText).toContain('修改一')
    expect(entry.diffs?.[1]?.newText).toContain('修改二')
    expect(entry.previewOmission).toBeUndefined()
    rememberWorkspaceEdit('unicode', 'long-line.md', '前', '字'.repeat(25_000))
    expect(readWorkspaceEdits('unicode')[0]?.previewOmission).toBe('size-limit')
  })
  it('does not relabel legacy missing snapshots as oversized differences', () => {
    const saved = JSON.stringify([{ id: 'old', path: 'old.py', time: 1 }])
    localStorage.setItem('legacy', saved)
    expect(readWorkspaceEdits('legacy')).toEqual([{ id: 'old', path: 'old.py', time: 1, source: 'manual' }])
    expect(localStorage.getItem('legacy')).toBe(saved)
  })
  it('bounds expensive comparisons separately from the stored diff size', () => {
    rememberWorkspaceEdit('bounded', 'huge.txt', 'a'.repeat(1_000_001), 'b'.repeat(1_000_001))
    expect(readWorkspaceEdits('bounded')[0]?.previewOmission).toBe('comparison-limit')
    expect(readWorkspaceEdits('bounded')[0]?.diffs).toBeUndefined()
    const oldLines = Array.from({ length: 1000 }, (_, index) => `old ${index} ${'a'.repeat(64)}`).join('\n')
    const newLines = Array.from({ length: 1000 }, (_, index) => `new ${index} ${'b'.repeat(64)}`).join('\n')
    rememberWorkspaceEdit('bounded', 'many-edits.txt', oldLines, newLines)
    expect(readWorkspaceEdits('bounded')[0]?.previewOmission).toBe('comparison-limit')
  })
  it('ignores malformed and oversized browser records', () => {
    localStorage.setItem('a', '{'); expect(readWorkspaceEdits('a')).toEqual([])
    localStorage.setItem('a', JSON.stringify([{ id: 'x', path: 'a', time: 0, diffs: [null] }]))
    expect(readWorkspaceEdits('a')).toEqual([])
    localStorage.setItem('a', ' '.repeat(256 * 1024 + 1)); expect(readWorkspaceEdits('a')).toEqual([])
  })
})
