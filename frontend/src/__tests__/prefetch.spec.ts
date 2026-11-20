import { describe, expect, it, vi } from 'vitest'

import * as contentCache from '../utils/contentCache'
import { PREFETCH_LIMIT, cancelPrefetch, scheduleIdlePrefetch } from '../utils/prefetch'
import type { ArticleContent } from '../api'

/**
 * 空闲预取的两条底线：
 *
 * 1. 只做本机已有的正文（调用方传进来的 fetch 默认带 `local_only`）；
 * 2. 切视图后旧任务不能再往缓存里写。
 */

function content(id: number, available = true): ArticleContent {
  return {
    available,
    html: available ? `<p>第 ${id} 篇</p>` : null,
    text: available ? `第 ${id} 篇` : null,
    source: available ? 'feed' : 'error',
    fetched_at: '2026-11-20T00:00:00Z',
    error: null,
  }
}

/** 立即执行，不真的等空闲——测试里不需要真延时。 */
const now = (task: () => void) => task()

describe('scheduleIdlePrefetch', () => {
  it('只预取前几条，且命中才写缓存', async () => {
    contentCache.clear()
    const ids = [1, 2, 3, 4, 5, 6, 7]
    const asked: number[] = []
    const fetchContent = vi.fn(async (id: number) => {
      asked.push(id)
      // 2 号库里没有正文
      return content(id, id !== 2)
    })

    scheduleIdlePrefetch(ids, { fetch: fetchContent, whenIdle: now })
    await vi.waitFor(() => expect(asked).toHaveLength(PREFETCH_LIMIT))

    expect(asked).toEqual([1, 2, 3, 4, 5])
    expect(contentCache.has(1)).toBe(true)
    expect(contentCache.has(2)).toBe(false)
    expect(contentCache.has(6)).toBe(false)
    contentCache.clear()
  })

  it('已在缓存里的条目不再请求', async () => {
    contentCache.clear()
    contentCache.set(1, content(1))
    const fetchContent = vi.fn(async (id: number) => content(id))

    scheduleIdlePrefetch([1, 2], { fetch: fetchContent, whenIdle: now })
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalledTimes(1))

    expect(fetchContent).toHaveBeenCalledWith(2)
    contentCache.clear()
  })

  it('同一条在途时不重复请求', async () => {
    contentCache.clear()
    cancelPrefetch()
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const fetchContent = vi.fn(async (id: number) => {
      await gate
      return content(id)
    })

    // 列表刷新两次（轮询里很常见），第一次还没跑完
    scheduleIdlePrefetch([1, 2], { fetch: fetchContent, whenIdle: now })
    scheduleIdlePrefetch([1, 2], { fetch: fetchContent, whenIdle: now })
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalled())

    release()
    await vi.waitFor(() => expect(contentCache.size()).toBe(2))
    expect(fetchContent).toHaveBeenCalledTimes(2)

    contentCache.clear()
    cancelPrefetch()
  })

  it('切视图后旧任务不再写缓存', async () => {
    contentCache.clear()
    // resolve 在 Promise 执行器里赋值，TS 的控制流分析看不到，用 ! 断言
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const fetchContent = vi.fn(async (id: number) => {
      await gate
      return content(id)
    })

    scheduleIdlePrefetch([1, 2], { fetch: fetchContent, whenIdle: now })
    // 让第一张图进入在途状态，再宣告视图已切换
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalled())
    cancelPrefetch()
    release()
    await Promise.resolve()
    await Promise.resolve()

    expect(contentCache.has(1)).toBe(false)
    expect(contentCache.has(2)).toBe(false)
    contentCache.clear()
  })
})
