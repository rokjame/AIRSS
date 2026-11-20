import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ArticleContent } from '../api'
import * as contentCache from '../utils/contentCache'
import {
  HOVER_DELAY_MS,
  MAX_INFLIGHT,
  hoverEnd,
  hoverReset,
  hoverStart,
} from '../utils/hoverPrefetch'

/**
 * 悬停预取的三条约束：
 * - 没停够就移开 → 不发请求；
 * - 同时最多 2 个在途；
 * - 超时的结果不写缓存。
 */

function content(id: number, available = true): ArticleContent {
  return {
    available,
    html: available ? `<p>第 ${id} 篇</p>` : null,
    text: available ? `第 ${id} 篇` : null,
    source: available ? 'fetch' : 'error',
    fetched_at: '2026-11-20T00:00:00Z',
    error: null,
  }
}

/** 假时钟：只让 setTimeout 走假时间，Promise 仍是微任务。 */
function useFakeTimers() {
  vi.useFakeTimers()
  afterEach(() => {
    vi.useRealTimers()
  })
}

describe('hoverStart', () => {
  it('阈值内移开不发请求', async () => {
    useFakeTimers()
    contentCache.clear()
    const fetchContent = vi.fn(async (id: number) => content(id))

    hoverStart(1, { fetch: fetchContent, delay: HOVER_DELAY_MS })
    vi.advanceTimersByTime(HOVER_DELAY_MS - 50)
    hoverEnd(1)
    vi.advanceTimersByTime(HOVER_DELAY_MS * 4)
    await vi.waitFor(() => expect(fetchContent).not.toHaveBeenCalled())

    contentCache.clear()
  })

  it('达到阈值后发一次请求并写缓存', async () => {
    useFakeTimers()
    contentCache.clear()
    const fetchContent = vi.fn(async (id: number) => content(id))

    hoverStart(1, { fetch: fetchContent, delay: HOVER_DELAY_MS })
    vi.advanceTimersByTime(HOVER_DELAY_MS + 10)
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalledTimes(1))
    await vi.waitFor(() => expect(contentCache.has(1)).toBe(true))

    expect(fetchContent).toHaveBeenCalledWith(1)
    contentCache.clear()
  })

  it('已有缓存时不发请求', async () => {
    useFakeTimers()
    contentCache.clear()
    contentCache.set(1, content(1))
    const fetchContent = vi.fn(async (id: number) => content(id))

    hoverStart(1, { fetch: fetchContent, delay: HOVER_DELAY_MS })
    vi.advanceTimersByTime(HOVER_DELAY_MS + 10)
    await Promise.resolve()

    expect(fetchContent).not.toHaveBeenCalled()
    contentCache.clear()
  })
})

describe('悬停预取节流', () => {
  it('同时在途不超过上限，其余排队', async () => {
    useFakeTimers()
    contentCache.clear()
    let active = 0
    let peak = 0
    const releases: (() => void)[] = []
    const fetchContent = vi.fn(async (id: number) => {
      active += 1
      peak = Math.max(peak, active)
      await new Promise<void>((resolve) => releases.push(resolve))
      active -= 1
      return content(id)
    })

    for (const id of [1, 2, 3, 4]) {
      hoverStart(id, { fetch: fetchContent, delay: 0 })
    }
    vi.advanceTimersByTime(10)
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalledTimes(MAX_INFLIGHT))
    expect(peak).toBe(MAX_INFLIGHT)

    // 放行在途的两个，排队的才会启动
    releases.shift()?.()
    releases.shift()?.()
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalledTimes(4))
    expect(peak).toBe(MAX_INFLIGHT)

    while (releases.length > 0) releases.shift()?.()
    await Promise.resolve()
    hoverReset()
    contentCache.clear()
  })

  it('超时的结果不写缓存', async () => {
    useFakeTimers()
    contentCache.clear()
    const fetchContent = vi.fn(async (id: number) => {
      // 迟迟不回来
      await new Promise((resolve) => setTimeout(resolve, 60_000))
      return content(id)
    })

    hoverStart(1, { fetch: fetchContent, delay: 0, timeout: 1000 })
    vi.advanceTimersByTime(10)
    await vi.waitFor(() => expect(fetchContent).toHaveBeenCalledTimes(1))

    vi.advanceTimersByTime(1100)
    await Promise.resolve()
    await Promise.resolve()

    expect(contentCache.has(1)).toBe(false)
    hoverReset()
    contentCache.clear()
  })
})
