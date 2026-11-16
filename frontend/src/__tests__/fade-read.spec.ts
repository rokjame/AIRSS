import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ArticleList from '../components/ArticleList.vue'
import { useFeedStore } from '../stores/feed'
import { useSettingsStore } from '../stores/settings'
import type { Article } from '../api'

/**
 * 已读渐隐。
 *
 * 断的是「这条卡片有没有带上降透明度的 class」，不是最终像素——jsdom 不排版，
 * 任何依赖实际透明度的断言都测不出真东西。
 */

function makeArticle(id: number, overrides: Partial<Article> = {}): Article {
  return {
    id,
    feed_id: 10,
    feed_title: 'BBC Chinese',
    title: `第 ${id} 篇文章`,
    url: `https://example.com/${id}`,
    author: '记者',
    published_at: new Date(Date.now() - id * 3600 * 1000).toISOString(),
    published_exact: true,
    image_url: null,
    audio_url: null,
    summary: `第 ${id} 篇的摘要`,
    is_read: false,
    is_favorite: false,
    is_read_later: false,
    is_hidden: false,
    ...overrides,
  }
}

function stubFetch(): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input)
      if (url.includes('/api/articles/counts')) {
        return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/subscriptions')) {
        return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
}

function mountList(articles: Article[]) {
  const feeds = useFeedStore()
  feeds.articles = articles
  return mount(ArticleList, {
    props: { articles },
    global: { stubs: { teleport: true } },
  })
}

const FADED = 'opacity-[0.55]'

function isFaded(wrapper: ReturnType<typeof mountList>, id: number): boolean {
  return wrapper.get(`[data-testid="article-row-${id}"]`).classes().includes(FADED)
}

describe('ArticleList 已读渐隐', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    stubFetch()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('默认关闭时读过的文章也不淡出', async () => {
    const settings = useSettingsStore()
    expect(settings.fadeRead).toBe(false)

    const wrapper = mountList([makeArticle(1, { is_read: true }), makeArticle(2)])
    await flushPromises()

    expect(isFaded(wrapper, 1)).toBe(false)
    expect(isFaded(wrapper, 2)).toBe(false)
  })

  it('开启后只有已读的淡出，未读保持全亮', async () => {
    const settings = useSettingsStore()
    settings.fadeRead = true

    const wrapper = mountList([
      makeArticle(1, { is_read: true }),
      makeArticle(2),
      makeArticle(3, { is_read: true }),
    ])
    await flushPromises()

    expect(isFaded(wrapper, 1)).toBe(true)
    expect(isFaded(wrapper, 2)).toBe(false)
    expect(isFaded(wrapper, 3)).toBe(true)
  })

  it('当前正在读的那一篇不淡出', async () => {
    const settings = useSettingsStore()
    const feeds = useFeedStore()
    settings.fadeRead = true

    const wrapper = mountList([makeArticle(1, { is_read: true }), makeArticle(2, { is_read: true })])
    feeds.openArticleId = 1
    await flushPromises()

    // 选中那篇被调暗，会让人以为它没被选中
    expect(isFaded(wrapper, 1)).toBe(false)
    expect(isFaded(wrapper, 2)).toBe(true)
  })

  it('移动端没有「当前打开的条目」，已读一律淡出', async () => {
    const settings = useSettingsStore()
    const feeds = useFeedStore()
    const ui = (await import('../stores/ui')).useUiStore()
    settings.fadeRead = true
    // isMobile 是 viewportWidth 的 computed，只能通过视口宽度驱动
    ui.viewportWidth = 480

    const wrapper = mountList([makeArticle(1, { is_read: true })])
    feeds.openArticleId = 1
    await flushPromises()

    expect(isFaded(wrapper, 1)).toBe(true)
  })
})
