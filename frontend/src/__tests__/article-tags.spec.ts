import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ArticleList from '../components/ArticleList.vue'
import { useFeedStore } from '../stores/feed'
import type { Article } from '../api'

/**
 * 标签胶囊。
 *
 * 断的是「渲染了几个胶囊、点了之后 store 的 tag 变成什么」，不断样式——
 * jsdom 不排版，class 之外的东西测不出来。真正的筛选结果由后端接口保证，
 * 这里只保证前端把参数传出去了。
 */

function makeArticle(id: number, overrides: Partial<Article> = {}): Article {
  return {
    id,
    feed_id: 10,
    feed_title: '少数派',
    title: `第 ${id} 篇文章`,
    url: `https://example.com/${id}`,
    author: '作者',
    published_at: new Date(Date.now() - id * 3600 * 1000).toISOString(),
    published_exact: true,
    image_url: null,
    audio_url: null,
    summary: `第 ${id} 篇的摘要`,
    is_read: false,
    is_favorite: false,
    is_read_later: false,
    is_hidden: false,
    tags: [],
    ...overrides,
  }
}

function stubFetch(): string[] {
  const urls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input)
      urls.push(url)
      if (url.includes('/api/articles/counts')) {
        return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/articles')) {
        return new Response(
          JSON.stringify({ articles: [], next_cursor: null, has_more: false, page_size: 50 }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
  return urls
}

function mountList(articles: Article[]) {
  const feeds = useFeedStore()
  feeds.articles = articles
  return mount(ArticleList, {
    props: { articles },
    global: { stubs: { teleport: true } },
  })
}

describe('ArticleList 标签胶囊', () => {
  let calls: string[] = []

  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    calls = stubFetch()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('没有标签的卡片不渲染标签行', () => {
    const wrapper = mountList([makeArticle(1)])

    expect(wrapper.find('[data-testid="article-tags"]').exists()).toBe(false)
  })

  it('最多显示三个标签，多出来的折成 +N', () => {
    const wrapper = mountList([
      makeArticle(1, { tags: ['前端', '性能优化', '浏览器', 'V8', '编译器'] }),
    ])

    const pills = wrapper.findAll('[data-testid^="article-tag-"]')
    expect(pills).toHaveLength(3)
    expect(pills.map((pill) => pill.text())).toEqual(['前端', '性能优化', '浏览器'])
    expect(wrapper.get('[data-testid="article-tags"]').text()).toContain('+2')
  })

  it('空白与重复标签被丢掉，不会占掉名额', () => {
    const wrapper = mountList([makeArticle(1, { tags: ['  ', '存储', '存储', ' 数据库 '] })])

    const pills = wrapper.findAll('[data-testid^="article-tag-"]')
    expect(pills.map((pill) => pill.text())).toEqual(['存储', '数据库'])
  })

  it('点标签把 tag 写进 store 并重新拉列表', async () => {
    const wrapper = mountList([makeArticle(1, { tags: ['存储'] })])
    const feeds = useFeedStore()

    await wrapper.get('[data-testid="article-tag-存储"]').trigger('click')
    await flushPromises()

    expect(feeds.tag).toBe('存储')
    expect(calls.some((url) => url.includes('tag=%E5%AD%98%E5%82%A8'))).toBe(true)
  })

  it('再点同一个标签等于取消筛选', async () => {
    const wrapper = mountList([makeArticle(1, { tags: ['存储'] })])
    const feeds = useFeedStore()

    await wrapper.get('[data-testid="article-tag-存储"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="article-tag-存储"]').trigger('click')
    await flushPromises()

    expect(feeds.tag).toBe('')
    // 第一次点标签的请求会带 tag，取消后最后一次请求不该再带
    expect(calls[calls.length - 1]).not.toContain('tag=')
  })

  it('点标签不触发卡片的打开事件', async () => {
    const wrapper = mountList([makeArticle(1, { tags: ['存储'] })])

    await wrapper.get('[data-testid="article-tag-存储"]').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('open')).toBeUndefined()
  })
})
