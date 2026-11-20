import { beforeEach, describe, expect, it } from 'vitest'

import type { ArticleContent } from '../api'
import { CACHE_CAPACITY, clear, get, has, set, size } from '../utils/contentCache'

function content(text: string): ArticleContent {
  return {
    available: true,
    html: `<p>${text}</p>`,
    text,
    source: 'fetch',
    fetched_at: '2026-11-20T00:00:00Z',
    error: null,
  }
}

describe('contentCache', () => {
  beforeEach(() => {
    clear()
  })

  it('存取一圈拿回同一份正文', () => {
    set(7, content('第七篇'))
    const hit = get(7)
    expect(hit?.text).toBe('第七篇')
    expect(has(7)).toBe(true)
  })

  it('没存过的返回 null', () => {
    expect(get(999)).toBeNull()
    expect(has(999)).toBe(false)
  })

  it('超过容量时淘汰最久未用的一条', () => {
    for (let id = 1; id <= CACHE_CAPACITY; id += 1) set(id, content(`第 ${id} 篇`))
    expect(size()).toBe(CACHE_CAPACITY)

    set(CACHE_CAPACITY + 1, content('新的一篇'))
    expect(size()).toBe(CACHE_CAPACITY)
    // 1 最久没被访问，先被淘汰
    expect(has(1)).toBe(false)
    expect(has(CACHE_CAPACITY + 1)).toBe(true)
  })

  it('命中过的条目不会被当成最久未用', () => {
    for (let id = 1; id <= CACHE_CAPACITY; id += 1) set(id, content(`第 ${id} 篇`))
    // 摸一下 1，让它变成最近用过；再插入新条目时被淘汰的应是 2
    get(1)
    set(CACHE_CAPACITY + 1, content('新的一篇'))

    expect(has(1)).toBe(true)
    expect(has(2)).toBe(false)
  })

  it('重复写同一个 id 不会让条数增长', () => {
    set(3, content('旧'))
    set(3, content('新'))
    expect(size()).toBe(1)
    expect(get(3)?.text).toBe('新')
  })

  it('清空后一条不剩', () => {
    set(1, content('一篇'))
    set(2, content('两篇'))
    clear()
    expect(size()).toBe(0)
    expect(get(1)).toBeNull()
  })
})
