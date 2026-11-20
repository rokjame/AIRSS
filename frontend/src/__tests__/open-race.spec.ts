import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ReadingView from '../views/ReadingView.vue'
import { clear as clearContentCache } from '../utils/contentCache'
import type { Article } from '../api'

/**
 * 快速连点两篇时，先发的那篇晚到不能盖掉后点的那篇。
 *
 * 缓存让 `content` 不再被无条件清空，正文区会一直显示着上一篇，
 * 假使旧响应后到，用户看到的就是「点了 B，内容却是 A」。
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

describe('ReadingView 连点两篇', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    clearContentCache()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    clearContentCache()
  })

  it('先发后到的正文不覆盖后点的那篇', async () => {
    const articles = [makeArticle(1), makeArticle(2)]
    // 让 1 号的正文请求一直挂着，直到我们手动放行
    let releaseFirst!: () => void
    const firstGate = new Promise<void>((resolve) => {
      releaseFirst = resolve
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method ?? 'GET'
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        if (url.includes('/api/changes')) {
          return new Response(JSON.stringify({ article_seq: 0, user_seq: 0, unread_total: 0 }), { status: 200 })
        }
        if (url.includes('/api/subscriptions')) {
          return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
        }
        if (url.includes('/state') && method === 'PATCH') {
          return new Response(JSON.stringify({ ok: true }), { status: 200 })
        }
        const matched = /\/api\/articles\/(\d+)\/content/.exec(url)
        if (matched) {
          const id = Number(matched[1])
          if (id === 1) await firstGate
          // 长度过 260 字，免得被判成摘要而触发自动抓全文（那是另一个路径）
          const body = `${`第 ${id} 篇正文 `.repeat(40)}`
          return new Response(
            JSON.stringify({
              available: true,
              html: `<p>${body}</p>`,
              text: body,
              source: 'feed',
              fetched_at: '2026-11-20T00:00:00Z',
              error: null,
            }),
            { status: 200 },
          )
        }
        if (/\/api\/articles\/\d+$/.test(url)) {
          return new Response(JSON.stringify({ ...articles[0], content: null }), { status: 200 })
        }
        return new Response(
          JSON.stringify({ articles, next_cursor: null, has_more: false, page_size: 50 }),
          { status: 200 },
        )
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/unread', name: 'unread', component: Blank },
        { path: '/unread/:articleId', name: 'unread-article', component: Blank },
      ],
    })
    await router.push('/unread')

    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    // 先点 1 号（正文请求挂住），不等它回来就点 2 号
    const rows = wrapper.findAll('[data-testid^="article-row-"]')
    expect(rows.length).toBe(2)
    void rows[0]!.trigger('click')
    await flushPromises()
    void rows[1]!.trigger('click')
    await flushPromises()

    // 放行 1 号那个迟到的响应
    releaseFirst()
    await flushPromises()
    await flushPromises()

    // 正文区此时应显示 2 号
    expect(wrapper.html()).toContain('第 2 篇正文')
    expect(wrapper.html()).not.toContain('第 1 篇正文')
  })
})
