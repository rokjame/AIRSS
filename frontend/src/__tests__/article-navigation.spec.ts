import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ArticleToolbar from '../components/ArticleToolbar.vue'
import ReadingView from '../views/ReadingView.vue'
import { useFeedStore } from '../stores/feed'
import type { Article } from '../api'

/**
 * 上下篇导航。
 *
 * 「跨分页」这件事没法在组件测试里真的发两次请求验证游标，
 * 所以这里断的是：末尾但 hasMore 时按钮仍可点、点下去会触发 loadMore。
 * 游标本身的语义由后端 `tests/test_article_list.py` 覆盖。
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

const Blank = { template: '<div />' }

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', redirect: '/unread' },
      { path: '/unread', name: 'unread', component: Blank },
      { path: '/unread/:articleId', name: 'unread-article', component: Blank },
      { path: '/subscriptions', name: 'subscriptions', component: Blank },
      { path: '/me', name: 'me', component: Blank },
    ],
  })
}

interface StubOptions {
  articles: Article[]
  hasMore?: boolean
  nextCursor?: number | null
}

function stubFetch(options: StubOptions) {
  const pages = [options.articles]
  let served = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url.includes('/api/articles/counts')) {
        return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/changes')) {
        return new Response(JSON.stringify({ article_seq: 0, user_seq: 0, unread_total: 0 }), {
          status: 200,
        })
      }
      if (url.includes('/api/subscriptions')) {
        return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/state') && method === 'PATCH') {
        return new Response(JSON.stringify({ ok: true }), { status: 200 })
      }
      if (/\/api\/articles\/\d+\/content/.test(url)) {
        return new Response(
          JSON.stringify({
            available: true,
            html: '<p>正文</p>',
            text: '正文',
            source: 'feed',
            fetched_at: '',
            error: null,
          }),
          { status: 200 },
        )
      }
      if (/\/api\/articles\/\d+$/.test(url)) {
        const id = Number(url.split('/').pop())
        return new Response(JSON.stringify({ ...makeArticle(id), content: null }), { status: 200 })
      }
      // 列表：第一次给 options.articles，之后按 hasMore 决定还有没有下一页
      const page = pages[served] ?? pages[pages.length - 1]
      const more = options.hasMore === true && served < pages.length
      served += 1
      return new Response(
        JSON.stringify({
          articles: page,
          next_cursor: more ? (options.nextCursor ?? 99) : null,
          has_more: more,
          page_size: 50,
        }),
        { status: 200 },
      )
    }),
  )
}

async function mountReader(articleId: number) {
  const router = makeRouter()
  await router.push({ name: 'unread-article', params: { articleId: String(articleId) } })
  const wrapper = mount(ReadingView, {
    props: { filter: 'unread', articleId },
    global: { plugins: [router] },
  })
  await flushPromises()
  return { wrapper, router, feeds: useFeedStore() }
}

describe('ArticleToolbar 上下篇按钮', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('两端都可走时两个按钮都能点，并各自发事件', async () => {
    const wrapper = mount(ArticleToolbar, {
      props: {
        article: makeArticle(2),
        content: null,
        hasPrevious: true,
        hasNext: true,
      },
    })

    await wrapper.get('[data-testid="action-previous"]').trigger('click')
    await wrapper.get('[data-testid="action-next"]').trigger('click')

    expect(wrapper.emitted('previous')).toHaveLength(1)
    expect(wrapper.emitted('next')).toHaveLength(1)
  })

  it('到头的一端禁用', async () => {
    const wrapper = mount(ArticleToolbar, {
      props: { article: makeArticle(1), content: null, hasPrevious: false, hasNext: true },
    })

    expect(wrapper.get('[data-testid="action-previous"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="action-next"]').attributes('disabled')).toBeUndefined()
  })
})

describe('ReadingView 上下篇导航', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('点下一篇会打开列表里的下一篇', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { wrapper, feeds } = await mountReader(2)

    expect(feeds.openArticleId).toBe(2)
    await wrapper.get('[data-testid="action-next"]').trigger('click')
    await flushPromises()

    expect(feeds.openArticleId).toBe(3)
  })

  it('点上一篇会打开列表里的上一篇', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { wrapper, feeds } = await mountReader(2)

    await wrapper.get('[data-testid="action-previous"]').trigger('click')
    await flushPromises()

    expect(feeds.openArticleId).toBe(1)
  })

  it('第一篇时上一篇禁用，最后一篇且没有下一页时下一篇禁用', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })

    const first = await mountReader(1)
    expect(first.wrapper.get('[data-testid="action-previous"]').attributes('disabled')).toBeDefined()

    const last = await mountReader(2)
    expect(last.wrapper.get('[data-testid="action-next"]').attributes('disabled')).toBeDefined()
  })

  it('已到列表末尾但还有下一页时下一篇仍可点，点了会先拉下一页', async () => {
    const first = [makeArticle(1), makeArticle(2)]
    const second = [makeArticle(3)]
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method ?? 'GET'
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        if (url.includes('/api/changes')) {
          return new Response(JSON.stringify({ article_seq: 0, user_seq: 0, unread_total: 0 }), {
            status: 200,
          })
        }
        if (url.includes('/api/subscriptions')) {
          return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
        }
        if (url.includes('/state') && method === 'PATCH') {
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        if (/\/api\/articles\/\d+\/content/.test(url)) {
          return new Response(
            JSON.stringify({
              available: true,
              html: '<p>正文</p>',
              text: '正文',
              source: 'feed',
              fetched_at: '',
              error: null,
            }),
            { status: 200 },
          )
        }
        if (/\/api\/articles\/\d+$/.test(url)) {
          const id = Number(url.split('/').pop())
          return new Response(JSON.stringify({ ...makeArticle(id), content: null }), { status: 200 })
        }
        // 带游标的第二页
        if (url.includes('cursor=')) {
          return new Response(
            JSON.stringify({ articles: second, next_cursor: null, has_more: false, page_size: 50 }),
            { status: 200 },
          )
        }
        return new Response(
          JSON.stringify({ articles: first, next_cursor: 3, has_more: true, page_size: 50 }),
          { status: 200 },
        )
      }),
    )

    const { wrapper, feeds } = await mountReader(2)
    expect(wrapper.get('[data-testid="action-next"]').attributes('disabled')).toBeUndefined()

    await wrapper.get('[data-testid="action-next"]').trigger('click')
    await flushPromises()

    // 翻到了新加载的那一页的第一篇
    expect(feeds.openArticleId).toBe(3)
  })

  it('按 J 到下一篇、按 K 到上一篇', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { feeds } = await mountReader(2)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }))
    await flushPromises()
    expect(feeds.openArticleId).toBe(3)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', bubbles: true }))
    await flushPromises()
    expect(feeds.openArticleId).toBe(2)
  })

  it('输入框里敲 J 不翻页', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { feeds } = await mountReader(2)

    const input = document.createElement('input')
    document.body.appendChild(input)
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }))
    await flushPromises()
    expect(feeds.openArticleId).toBe(2)
    document.body.removeChild(input)
  })

  it('卸载后不再响应键盘', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { wrapper, feeds } = await mountReader(2)

    wrapper.unmount()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }))
    await flushPromises()

    expect(feeds.openArticleId).not.toBe(3)
  })
})
