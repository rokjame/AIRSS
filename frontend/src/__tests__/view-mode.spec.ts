import { describe, expect, it } from 'vitest'

import type { Subscription } from '../api'
import { hasViewModeOverride, resolveViewMode } from '../utils/viewMode'

function sub(feedId: number, viewMode: string): Subscription {
  return {
    feed_id: feedId,
    category: '',
    position: 0,
    custom_title: null,
    unread_count: 0,
    created_at: '2026-01-01T00:00:00.000000Z',
    view_mode: viewMode,
    feed: {
      id: feedId,
      url: `https://example.com/${feedId}`,
      title: `源 ${feedId}`,
      link: null,
      image_url: null,
      description: null,
      source_type: 'rss',
      visibility: 'public',
      owner_id: null,
      listed: true,
      last_success_at: null,
      last_error: null,
      failure_count: 0,
    },
  }
}

describe('resolveViewMode', () => {
  it('没有订阅记录时回落到全局设置', () => {
    expect(resolveViewMode([], 1, 'webpage')).toBe('webpage')
    expect(resolveViewMode([], 1, 'rendered')).toBe('rendered')
  })

  it('订阅上的空串表示跟随全局', () => {
    expect(resolveViewMode([sub(1, '')], 1, 'webpage')).toBe('webpage')
    expect(resolveViewMode([sub(1, '')], 1, 'rendered')).toBe('rendered')
  })

  it('订阅上的明确取值覆盖全局，且不影响其他源', () => {
    const subs = [sub(1, 'rendered'), sub(2, '')]
    expect(resolveViewMode(subs, 1, 'webpage')).toBe('rendered')
    expect(resolveViewMode(subs, 2, 'webpage')).toBe('webpage')
  })

  it('无法识别的取值按未设置处理，不会把阅读器卡在空白模式', () => {
    expect(resolveViewMode([sub(1, 'iframe')], 1, 'rendered')).toBe('rendered')
  })
})

describe('hasViewModeOverride', () => {
  it('只有明确取值才算覆盖', () => {
    expect(hasViewModeOverride([sub(1, 'webpage')], 1)).toBe(true)
    expect(hasViewModeOverride([sub(1, 'rendered')], 1)).toBe(true)
    expect(hasViewModeOverride([sub(1, '')], 1)).toBe(false)
    expect(hasViewModeOverride([], 1)).toBe(false)
  })
})
