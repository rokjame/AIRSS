import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ReadingView from '../views/ReadingView.vue'
import { clear as clearContentCache } from '../utils/contentCache'
import type { Article } from '../api'

/**
 * 打开文章时的正文取数。
 *
 * 断的是「第二次打开同一篇有没有再发 /content」——这正是用户抱怨的
 * 「每次点同一篇都要重新加载」。缓存是模块级的，所以每个用例都要清。
 */

function makeArticle(id: number): Article {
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
  }
}

const Blank = { template: '<div />' }

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/unread', name: 'unread', component: Blank },
      { path: '/unread/:articleId', name: 'unread-article', component: Blank },
    ],
  })
}

/** 记录每一次正文请求，用来断言缓存有没有生效。 */
function stubFetch(): { contentCalls: string[] } {
  const contentCalls: string[] = []
  const article = makeArticle(1)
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
        // 只记「打开文章」这条路径；列表空闲预取带 local_only，不该算进来
        if (!url.includes('local_only=true')) contentCalls.push(url)
        return new Response(
          JSON.stringify({
            available: true,
            html: '<p>正文</p>',
            text: '正文',
            source: 'feed',
            fetched_at: '2026-11-20T00:00:00Z',
            error: null,
          }),
          { status: 200 },
        )
      }
      if (/\/api\/articles\/\d+$/.test(url)) {
        return new Response(JSON.stringify({ ...article, content: null }), { status: 200 })
      }
      return new Response(
        JSON.stringify({ articles: [article], next_cursor: null, has_more: false, page_size: 50 }),
        { status: 200 },
      )
    }),
  )
  return { contentCalls }
}

async function mountReader(id: number) {
  const router = makeRouter()
  await router.push({ name: 'unread-article', params: { articleId: String(id) } })
  const wrapper = mount(ReadingView, {
    props: { filter: 'unread', articleId: id },
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  return wrapper
}

describe('ReadingView 正文缓存', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    clearContentCache()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    clearContentCache()
  })

  it('第一次打开会取正文', async () => {
    const { contentCalls } = stubFetch()
    await mountReader(1)
    expect(contentCalls).toHaveLength(1)
  })

  it('第二次打开同一篇不再取正文', async () => {
    const { contentCalls } = stubFetch()

    const first = await mountReader(1)
    expect(contentCalls).toHaveLength(1)
    first.unmount()

    // 新的 pinia（等于换了个会话内的新页面），但模块级缓存还在
    setActivePinia(createPinia())
    await mountReader(1)
    expect(contentCalls).toHaveLength(1)
  })

  it('清空缓存后重新打开会再取一次', async () => {
    const { contentCalls } = stubFetch()

    const first = await mountReader(1)
    expect(contentCalls).toHaveLength(1)
    first.unmount()

    clearContentCache()
    setActivePinia(createPinia())
    await mountReader(1)
    expect(contentCalls).toHaveLength(2)
  })
})
