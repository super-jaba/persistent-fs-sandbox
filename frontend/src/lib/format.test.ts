import { describe, expect, it } from 'vitest'

import { formatBytes, formatDuration, formatRelativeDay, shortWorkspaceId } from './format'

describe('formatBytes', () => {
  it.each([
    [0, '0 B'],
    [1023, '1023 B'],
    [4 * 1024, '4 KB'],
    [1.5 * 1024, '1.5 KB'],
    [31 * 1024, '31 KB'],
    [2.4 * 1024 * 1024, '2.4 MB'],
  ])('%d -> %s', (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected)
  })
})

describe('formatRelativeDay', () => {
  const now = new Date(2026, 10, 11, 20, 0)

  it('names today and yesterday', () => {
    expect(formatRelativeDay(new Date(2026, 10, 11, 8, 12).toISOString(), now)).toMatch(/^today, /)
    expect(formatRelativeDay(new Date(2026, 10, 10, 23, 59).toISOString(), now)).toBe('yesterday')
  })

  it('adds the year only for other years', () => {
    expect(formatRelativeDay(new Date(2026, 10, 9).toISOString(), now)).not.toMatch(/2026/)
    expect(formatRelativeDay(new Date(2025, 10, 9).toISOString(), now)).toMatch(/2025/)
  })
})

describe('formatDuration', () => {
  it.each([
    [0, '0:00'],
    [42_400, '0:42'],
    [72_000, '1:12'],
    [3_725_000, '1:02:05'],
  ])('%d ms -> %s', (ms, expected) => {
    expect(formatDuration(ms)).toBe(expected)
  })
})

describe('shortWorkspaceId', () => {
  it('keeps the first eight characters', () => {
    expect(shortWorkspaceId('0196f7a1-0b2a-7c1d-9e3f-5a7b9c1d3e5f')).toBe('ws·0196f7a1')
  })
})
