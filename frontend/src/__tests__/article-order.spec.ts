import { setActivePinia, createPinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Article } from '../api'
import { useFeedStore } from '../stores/feed'

/**
 * 列表顺序。
 *
 * 服务端按 `published_at DESC, id DESC` 返回。前端合并「本页新出现的条目」
 * 与「钉住不走的已读条目」时，必须保持这个顺序：读掉一篇之后服务端第一页
 * 的边界会往前推一格，补进来的是更老的文章，放顶部就会让「3 小时前」压在
 * 「1 分钟前」上面。
 */

const BASE = Date.parse('2026-11-23T05:00:00.000000Z')

function makeArticle(id: number, minutesAgo: number, overrides: Partial<Article> = {}): Article {
  return {
    id,
    feed_id: 10,
    feed_title: '金十数据',
    title: `第 ${id} 篇`,
    url: `https://example.com/${id}`,
    author: '',
    published_at: new Date(BASE - minutesAgo * 60_000).toISOString(),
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

/** 让列表请求返回给定条目；其余请求（标记已读等）一律成功。 */
function stubArticles(items: Article[]): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input)
      if (url.includes('/api/articles') && !url.includes('/state')) {
        return new Response(
          JSON.stringify({ articles: items, next_cursor: null, has_more: false }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
}

function ids(store: ReturnType<typeof useFeedStore>): number[] {
  return store.articles.map((item) => item.id)
}

describe('列表合并后的顺序', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('分页边界推进后补进来的旧文章不会被顶到最上面', async () => {
    stubArticles([makeArticle(103, 3), makeArticle(104, 240)])
    const store = useFeedStore()
    // 第一页：1 分钟前、2 分钟前的最新两条，都点开过
    store.articles = [makeArticle(101, 1), makeArticle(102, 2)]
    await store.markRead(store.articles[0]!, true)
    await store.markRead(store.articles[1]!, true)

    // 服务端第一页边界往前推：返回第三条（3 分钟前）与一条 4 小时前的
    await store.loadArticles()

    expect(ids(store)).toEqual([101, 102, 103, 104])
  })

  it('新入库的文章仍然排在最前', async () => {
    stubArticles([makeArticle(200, 0), makeArticle(101, 30), makeArticle(102, 40)])
    const store = useFeedStore()
    store.articles = [makeArticle(101, 30), makeArticle(102, 40)]

    await store.loadArticles()

    expect(ids(store)).toEqual([200, 101, 102])
  })

  it('同一时刻的多条按 id 倒序，与服务端的次级排序一致', async () => {
    stubArticles([makeArticle(302, 5), makeArticle(301, 5), makeArticle(300, 5)])
    const store = useFeedStore()

    await store.loadArticles()

    expect(ids(store)).toEqual([302, 301, 300])
  })

  it('钉住的已读条目留在列表里，但按自己的发布时间就位', async () => {
    stubArticles([makeArticle(201, 0), makeArticle(101, 1)])
    const store = useFeedStore()
    const pinned = makeArticle(150, 3)
    await store.markRead(pinned, true)
    store.articles = [makeArticle(101, 1), pinned, makeArticle(102, 5)]

    // 服务端不再返回已读的那条，只给最新的两条
    await store.loadArticles()

    expect(ids(store)).toEqual([201, 101, 150])
    // 留下的还是本地那份（已读），不是服务端补回来的副本
    expect(store.articles.find((item) => item.id === 150)?.is_read).toBe(true)
  })

  it('时间戳坏掉的条目当作最旧，不会窜到最前面', async () => {
    stubArticles([
      makeArticle(101, 1),
      makeArticle(900, 0, { published_at: 'not-a-date' }),
      makeArticle(102, 2),
    ])
    const store = useFeedStore()
    store.articles = [makeArticle(101, 1)]

    await store.loadArticles()

    expect(ids(store)).toEqual([101, 102, 900])
  })
})
