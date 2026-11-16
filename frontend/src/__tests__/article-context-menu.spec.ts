import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ArticleList from '../components/ArticleList.vue'
import { useFeedStore } from '../stores/feed'
import type { Article } from '../api'

/**
 * 右键菜单与「以某篇为界批量标读」。
 *
 * 这里只测 ArticleList 自己的行为：菜单开合、payload 里的锚点与方向、
 * 以及本地状态只改锚点同一侧。批量标读的 SQL 语义由
 * `tests/test_mark_read_http.py` 覆盖。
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

interface Call {
  url: string
  method: string
  body: string
}

function stubFetch(): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = String(input)
      calls.push({ url, method: init?.method ?? 'GET', body: String(init?.body ?? '') })
      if (url.includes('/api/articles/mark-all-read')) {
        return new Response(JSON.stringify({ marked: 2 }), { status: 200 })
      }
      if (url.includes('/api/articles/counts')) {
        return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/subscriptions')) {
        return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
  return calls
}

function mountList(articles: Article[]) {
  const store = useFeedStore()
  // 本地状态只改锚点同一侧的逻辑读的是 store 里的列表，
  // 不是组件 props——两者在真实界面里指向同一批对象。
  store.articles = articles
  return {
    store,
    wrapper: mount(ArticleList, {
      props: { articles },
      global: { stubs: { teleport: true } },
    }),
  }
}

async function openMenuOn(wrapper: ReturnType<typeof mountList>['wrapper'], id: number) {
  await wrapper.get(`[data-testid="article-row-${id}"]`).trigger('contextmenu', {
    clientX: 120,
    clientY: 160,
  })
  await flushPromises()
}

describe('ArticleList 右键菜单', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('右键点卡片才打开菜单，左键不打开', async () => {
    stubFetch()
    const articles = [makeArticle(1), makeArticle(2)]
    const { wrapper } = mountList(articles)

    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(false)
    await wrapper.get('[data-testid="article-row-1"]').trigger('click')
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(false)

    await openMenuOn(wrapper, 1)
    const menu = wrapper.get('[data-testid="article-context-menu"]')
    expect(menu.attributes('role')).toBe('menu')
    // 七项操作齐全
    for (const id of [
      'menu-toggle-read',
      'menu-toggle-favorite',
      'menu-toggle-read-later',
      'menu-mark-below',
      'menu-mark-above',
      'menu-hide',
      'menu-open-original',
    ]) {
      expect(menu.find(`[data-testid="${id}"]`).exists()).toBe(true)
    }
  })

  it('「此条及以下全读」带上锚点与 before 方向', async () => {
    const calls = stubFetch()
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    const { wrapper } = mountList(articles)

    await openMenuOn(wrapper, 2)
    await wrapper.get('[data-testid="menu-mark-below"]').trigger('click')
    await flushPromises()

    const post = calls.find((call) => call.url.includes('/api/articles/mark-all-read'))
    expect(post?.method).toBe('POST')
    const payload = JSON.parse(post!.body)
    expect(payload.bound_article_id).toBe(2)
    expect(payload.bound_direction).toBe('before')
    // 点了菜单项就收起菜单
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(false)
  })

  it('「此条及以上全读」带上锚点与 after 方向', async () => {
    const calls = stubFetch()
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    const { wrapper } = mountList(articles)

    await openMenuOn(wrapper, 2)
    await wrapper.get('[data-testid="menu-mark-above"]').trigger('click')
    await flushPromises()

    const post = calls.find((call) => call.url.includes('/api/articles/mark-all-read'))
    expect(JSON.parse(post!.body)).toMatchObject({
      bound_article_id: 2,
      bound_direction: 'after',
    })
  })

  it('本地只把锚点同一侧标成已读，另一侧不动', async () => {
    stubFetch()
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    const { wrapper, store } = mountList(articles)

    await openMenuOn(wrapper, 2)
    await wrapper.get('[data-testid="menu-mark-below"]').trigger('click')
    await flushPromises()

    // 第 2 篇及更早（索引更大）被标读，第 1 篇保持未读
    expect(store.articles.map((item) => item.is_read)).toEqual([false, true, true])
  })

  it('「标为已读」在不带锚点时仍然可用', async () => {
    stubFetch()
    const articles = [makeArticle(1)]
    const { wrapper } = mountList(articles)

    await openMenuOn(wrapper, 1)
    expect(wrapper.get('[data-testid="menu-toggle-read"]').text()).toContain('标为已读')
    expect(wrapper.get('[data-testid="menu-toggle-favorite"]').text()).toContain('收藏')
    expect(wrapper.get('[data-testid="menu-toggle-read-later"]').text()).toContain('稍后读')
  })

  it('已读文章的菜单项切换成反向文案', async () => {
    stubFetch()
    const articles = [makeArticle(1, { is_read: true, is_favorite: true, is_read_later: true })]
    const { wrapper } = mountList(articles)

    await openMenuOn(wrapper, 1)
    expect(wrapper.get('[data-testid="menu-toggle-read"]').text()).toContain('标为未读')
    expect(wrapper.get('[data-testid="menu-toggle-favorite"]').text()).toContain('取消收藏')
    expect(wrapper.get('[data-testid="menu-toggle-read-later"]').text()).toContain('移出稍后读')
  })

  it('没有原文链接时「在浏览器中打开」置灰', async () => {
    stubFetch()
    const articles = [makeArticle(1, { url: null })]
    const { wrapper } = mountList(articles)

    await openMenuOn(wrapper, 1)
    expect(wrapper.get('[data-testid="menu-open-original"]').attributes('disabled')).toBeDefined()
  })

  it('Escape 与点到别处都会收起菜单', async () => {
    stubFetch()
    const articles = [makeArticle(1)]
    const { wrapper } = mountList(articles)

    await openMenuOn(wrapper, 1)
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(false)

    await openMenuOn(wrapper, 1)
    document.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(false)
  })

  it('换一批文章就把菜单关掉', async () => {
    stubFetch()
    const { wrapper, store } = mountList([makeArticle(1)])

    await openMenuOn(wrapper, 1)
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(true)

    store.articles = [makeArticle(2)]
    await flushPromises()
    expect(wrapper.find('[data-testid="article-context-menu"]').exists()).toBe(false)
  })
})
