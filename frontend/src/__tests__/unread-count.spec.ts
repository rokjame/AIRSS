import { setActivePinia, createPinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Article } from '../api'
import { useFeedStore } from '../stores/feed'

/**
 * 未读角标的口径。
 *
 * 服务端把「未读」定义成「既没读、也没隐藏」（见 airss/reader/state.py 的
 * `_upsert_state_sync`），前端本地乐观更新必须用同一口径，否则点完隐藏
 * 角标要等 5 秒轮询才对齐，中间那几秒是错的。
 */

function makeArticle(id: number, overrides: Partial<Article> = {}): Article {
  return {
    id,
    feed_id: 10,
    feed_title: '源',
    title: `第 ${id} 篇`,
    url: `https://example.com/${id}`,
    author: '',
    published_at: new Date(Date.now() - id * 3600 * 1000).toISOString(),
    published_exact: true,
    image_url: null,
    audio_url: null,
    summary: '',
    is_read: false,
    is_favorite: false,
    is_read_later: false,
    is_hidden: false,
    ...overrides,
  }
}

function stubFetch(ok = true): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input)
      if (!ok) return new Response(JSON.stringify({ detail: 'boom' }), { status: 500 })
      if (url.includes('/api/subscriptions')) {
        return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/articles/counts')) {
        return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/articles')) {
        return new Response(JSON.stringify({ articles: [], next_cursor: null, has_more: false }), {
          status: 200,
        })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
}

function prime(store: ReturnType<typeof useFeedStore>): void {
  store.unreadTotal = 5
  store.unreadByFeed = { 10: 3 }
}

describe('未读角标与隐藏的关系', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('隐藏一篇未读文章，角标立刻减一', async () => {
    stubFetch()
    const store = useFeedStore()
    const article = makeArticle(1)
    store.articles = [article]
    prime(store)

    await store.hide(article)

    expect(store.unreadTotal).toBe(4)
    expect(store.unreadByFeed[10]).toBe(2)
  })

  it('隐藏一篇已读文章，角标不动', async () => {
    stubFetch()
    const store = useFeedStore()
    const article = makeArticle(1, { is_read: true })
    store.articles = [article]
    prime(store)

    await store.hide(article)

    expect(store.unreadTotal).toBe(5)
    expect(store.unreadByFeed[10]).toBe(3)
  })

  it('隐藏请求失败时角标回滚', async () => {
    stubFetch(false)
    const store = useFeedStore()
    const article = makeArticle(1)
    store.articles = [article]
    prime(store)

    await expect(store.hide(article)).rejects.toBeTruthy()

    expect(store.unreadTotal).toBe(5)
    expect(store.unreadByFeed[10]).toBe(3)
  })

  it('给已隐藏的文章标已读，角标不重复减', async () => {
    stubFetch()
    const store = useFeedStore()
    // 理论上列表里看不到隐藏文章，但轮询拿到旧快照时可能出现
    const article = makeArticle(1, { is_hidden: true })
    store.articles = [article]
    prime(store)

    await store.markRead(article, true)

    expect(store.unreadTotal).toBe(5)
    expect(store.unreadByFeed[10]).toBe(3)
  })

  it('标记已读请求失败时角标精确回滚', async () => {
    stubFetch(false)
    const store = useFeedStore()
    const article = makeArticle(1)
    store.articles = [article]
    prime(store)

    await expect(store.markRead(article, true)).rejects.toBeTruthy()

    expect(store.unreadTotal).toBe(5)
    expect(store.unreadByFeed[10]).toBe(3)
    expect(article.is_read).toBe(false)
  })
})
