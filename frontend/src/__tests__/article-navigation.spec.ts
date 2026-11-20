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

  it('翻到下一篇时正文回到顶部', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { wrapper } = await mountReader(2)

    const scroller = wrapper.get('[data-testid="reader-scroll"]').element as HTMLElement
    // jsdom 不做布局，scrollHeight 恒为 0；手动摆一个「已经往下读了一段」的状态
    Object.defineProperty(scroller, 'scrollHeight', { value: 4000, configurable: true })
    Object.defineProperty(scroller, 'clientHeight', { value: 800, configurable: true })
    scroller.scrollTop = 2600

    await wrapper.get('[data-testid="action-next"]').trigger('click')
    await flushPromises()

    expect(scroller.scrollTop).toBe(0)
  })
})

describe('阅读页单键操作', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('S 切换收藏，T 切换稍后读，M 切换已读', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    const { feeds } = await mountReader(1)
    const article = feeds.articles[0]!

    expect(article.is_favorite).toBe(false)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', bubbles: true }))
    await flushPromises()
    expect(article.is_favorite).toBe(true)

    expect(article.is_read_later).toBe(false)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 't', bubbles: true }))
    await flushPromises()
    expect(article.is_read_later).toBe(true)

    // 打开即已读，再按一次改回未读
    expect(article.is_read).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'm', bubbles: true }))
    await flushPromises()
    expect(article.is_read).toBe(false)
  })

  it('大写键位同样生效', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    const { feeds } = await mountReader(1)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'S', bubbles: true }))
    await flushPromises()
    expect(feeds.articles[0]!.is_favorite).toBe(true)
  })

  it('输入框里敲单键不触发操作', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    const { feeds } = await mountReader(1)

    const input = document.createElement('input')
    document.body.appendChild(input)
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 's', bubbles: true }))
    await flushPromises()
    expect(feeds.articles[0]!.is_favorite).toBe(false)
    document.body.removeChild(input)
  })

  it('H 隐藏当前篇后自动翻到下一篇', async () => {
    const articles = [makeArticle(1), makeArticle(2), makeArticle(3)]
    stubFetch({ articles })
    const { feeds } = await mountReader(2)
    expect(feeds.openArticleId).toBe(2)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'h', bubbles: true }))
    await flushPromises()

    // 第 2 篇从列表里消失，正文切到原本的下一篇
    expect(feeds.articles.map((item) => item.id)).not.toContain(2)
    expect(feeds.openArticleId).toBe(3)
  })

  it('隐藏列表最后一篇时退回上一篇', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    const { feeds } = await mountReader(2)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'h', bubbles: true }))
    await flushPromises()

    expect(feeds.openArticleId).toBe(1)
  })
})

describe('阅读位置记忆', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  /** jsdom 不做布局，scrollHeight/clientHeight 都是 0；这里摆一份固定几何 */
  function setGeometry(el: HTMLElement, scrollHeight: number, clientHeight: number): void {
    Object.defineProperty(el, 'scrollHeight', { value: scrollHeight, configurable: true })
    Object.defineProperty(el, 'clientHeight', { value: clientHeight, configurable: true })
  }

  it('翻到下一篇时把上一篇读到哪儿记下来', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    const { wrapper } = await mountReader(1)

    const scroller = wrapper.get('[data-testid="reader-scroll"]').element as HTMLElement
    setGeometry(scroller, 4000, 800)
    scroller.scrollTop = 1600 // 0.5
    // jsdom 改 scrollTop 不会派发 scroll 事件，手动补一次
    scroller.dispatchEvent(new Event('scroll'))
    await wrapper.get('[data-testid="action-next"]').trigger('click')
    await flushPromises()

    const raw = JSON.parse(localStorage.getItem('airss.reading.progress.v1') ?? '{}')
    expect(raw['1'].ratio).toBeCloseTo(0.5, 3)
  })

  it('重新打开有记录的篇会滚回原位，没记录的从头开始', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    localStorage.setItem(
      'airss.reading.progress.v1',
      JSON.stringify({ '2': { ratio: 0.4, at: Date.now() } }),
    )
    const { wrapper } = await mountReader(1)

    const scroller = wrapper.get('[data-testid="reader-scroll"]').element as HTMLElement
    setGeometry(scroller, 4000, 800)

    await wrapper.get('[data-testid="action-next"]').trigger('click')
    await flushPromises()
    // 恢复是分几拍做的，等定时器落地
    await new Promise((resolve) => setTimeout(resolve, 300))

    expect(scroller.scrollTop).toBeCloseTo(0.4 * 3200, 0)
  })

  it('读到文末的篇不记位置，下次从头开始', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    stubFetch({ articles })
    const { wrapper } = await mountReader(1)

    const scroller = wrapper.get('[data-testid="reader-scroll"]').element as HTMLElement
    setGeometry(scroller, 4000, 800)
    scroller.scrollTop = 3200 // 文末
    await wrapper.get('[data-testid="action-next"]').trigger('click')
    await flushPromises()

    const raw = JSON.parse(localStorage.getItem('airss.reading.progress.v1') ?? '{}')
    expect(raw['1']).toBeUndefined()
  })
})
