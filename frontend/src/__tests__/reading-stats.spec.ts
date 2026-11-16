import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import ReadingStatsView from '../views/ReadingStatsView.vue'
import type { ReadingStats } from '../api'

function makeStats(overrides: Partial<ReadingStats> = {}): ReadingStats {
  return {
    period: 'week',
    offset: 0,
    label: '2026-03-09 ~ 2026-03-15',
    start: '2026-03-09T00:00:00+00:00',
    end: '2026-03-16T00:00:00+00:00',
    reads: 12,
    articles: 9,
    feeds: 3,
    active_days: 4,
    series: [
      { bucket: '2026-03-09', reads: 5 },
      { bucket: '2026-03-11', reads: 7 },
    ],
    by_feed: [
      { feed_id: 2, feed_title: 'BBC Chinese', reads: 8 },
      { feed_id: 12, feed_title: '少数派', reads: 4 },
    ],
    by_hour: [0, 0, 1, 0, 0, 0, 0, 0, 2, 3, 4, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0],
    unread_backlog: 42,
    can_navigate: true,
    has_previous: true,
    has_next: false,
    tz_minutes: 480,
    ...overrides,
  }
}

function stub(stats: ReadingStats, onCall?: (url: string) => void) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input)
      onCall?.(url)
      if (url.includes('/api/reading/stats')) {
        return new Response(JSON.stringify(stats), { status: 200 })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
}

describe('ReadingStatsView 阅读统计页', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('挂载即拉取本周统计，四张总量卡与来源排行按接口数据渲染', async () => {
    const urls: string[] = []
    stub(makeStats(), (url) => urls.push(url))

    const wrapper = mount(ReadingStatsView)
    await flushPromises()

    expect(urls.some((url) => url.includes('/api/reading/stats'))).toBe(true)
    // 请求必须带上浏览器时区，否则日界会按 UTC 切
    expect(urls.find((url) => url.includes('/api/reading/stats'))).toContain('tz_minutes=')

    const text = wrapper.text()
    expect(text).toContain('2026-03-09 ~ 2026-03-15')
    expect(text).toContain('12')
    expect(text).toContain('BBC Chinese')
    expect(text).toContain('少数派')
  })

  it('柱状条为没有阅读记录的日期补 0，避免相邻两天连成斜坡', async () => {
    stub(makeStats())
    const wrapper = mount(ReadingStatsView)
    await flushPromises()

    // 3/9 ~ 3/15 共 7 根柱子，接口只给了 2 天
    const bars = wrapper.findAll('.group.flex.h-full')
    const dayBars = bars.filter((bar) => bar.attributes('title')?.startsWith('2026-03'))
    expect(dayBars).toHaveLength(7)
    expect(dayBars.map((bar) => bar.attributes('title'))).toEqual([
      '2026-03-09 · 5 次',
      '2026-03-10 · 0 次',
      '2026-03-11 · 7 次',
      '2026-03-12 · 0 次',
      '2026-03-13 · 0 次',
      '2026-03-14 · 0 次',
      '2026-03-15 · 0 次',
    ])
  })

  it('切换周期与翻页都会重新请求，offset 随翻页增减', async () => {
    const urls: string[] = []
    stub(makeStats(), (url) => urls.push(url))

    const wrapper = mount(ReadingStatsView)
    await flushPromises()

    const monthTab = wrapper.findAll('button').find((btn) => btn.text() === '按月')
    expect(monthTab).toBeDefined()
    await monthTab!.trigger('click')
    await flushPromises()
    expect(urls.some((url) => url.includes('period=month') && url.includes('offset=0'))).toBe(true)

    await wrapper.get('[aria-label="上一期"]').trigger('click')
    await flushPromises()
    expect(urls.some((url) => url.includes('period=month') && url.includes('offset=1'))).toBe(true)
  })

  it('没有阅读记录时给出空态，并禁用生成报告按钮', async () => {
    stub(
      makeStats({
        reads: 0,
        articles: 0,
        feeds: 0,
        active_days: 0,
        series: [],
        by_feed: [],
        by_hour: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
      }),
    )
    const wrapper = mount(ReadingStatsView)
    await flushPromises()

    expect(wrapper.text()).toContain('还没有阅读记录')
    const reportBtn = wrapper.findAll('button').find((btn) => btn.text().includes('生成报告'))
    expect(reportBtn).toBeDefined()
    expect(reportBtn!.attributes('disabled')).toBeDefined()
  })

  it('报告生成后按 topics / reading_order / caveats 渲染，并把编号换成文章链接', async () => {
    const payload = {
      overview: '这一周你主要在读芯片与教育两条线。',
      topics: [
        { title: '芯片供应链', summary: '两篇文章都在讲产能。', source_ids: [1, 2] },
      ],
      reading_order: [{ source_id: 1, reason: '先看背景再看分析。' }],
      caveats: ['第二篇只有摘要。'],
      sources: [
        {
          id: 1,
          article_id: 101,
          title: '产能吃紧',
          url: 'https://example.com/101',
          feed: 'BBC Chinese',
          kind: 'cached',
          characters: 3200,
          truncated: false,
        },
        {
          id: 2,
          article_id: 102,
          title: '英伟达财报前瞻',
          url: 'https://example.com/102',
          feed: '少数派',
          kind: 'rss_excerpt',
          characters: 120,
          truncated: false,
        },
      ],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/api/reading/stats')) {
          return new Response(JSON.stringify(makeStats()), { status: 200 })
        }
        if (url.includes('/api/reading/report')) {
          expect(init?.method).toBe('POST')
          return new Response(
            JSON.stringify({
              id: 7,
              kind: 'reading_report',
              status: 'done',
              progress: 9,
              total: 9,
              result: JSON.stringify(payload),
              error: null,
              created_at: '2026-03-16T00:00:00+00:00',
              updated_at: '2026-03-16T00:00:30+00:00',
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    const wrapper = mount(ReadingStatsView)
    await flushPromises()

    const reportBtn = wrapper.findAll('button').find((btn) => btn.text().includes('生成报告'))
    await reportBtn!.trigger('click')
    await flushPromises()

    const report = wrapper.get('[data-testid="reading-report"]')
    expect(report.text()).toContain('芯片供应链')
    expect(report.text()).toContain('两篇文章都在讲产能。')
    // 编号 1 解析成标题与站内链接
    expect(report.text()).toContain('产能吃紧')
    expect(report.text()).toContain('第二篇只有摘要。')
    const links = report.findAll('a')
    expect(links.some((link) => link.attributes('href') === '/a/101')).toBe(true)
    expect(links.some((link) => link.attributes('href') === '/a/102')).toBe(true)
    // 摘要来源要标出来，读者才知道这条结论的分量
    expect(report.text()).toContain('仅摘要')
  })
})
