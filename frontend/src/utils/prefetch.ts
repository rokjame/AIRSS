/**
 * 列表空闲预取。
 *
 * 用户滚列表不等于「想读哪篇」，所以这一层只搬库里已经有的正文：
 * 请求一律带 `local_only`，命中就进缓存，未命中静默跳过。
 * 一旦这里改成普通 `/content`，滚动列表就会替用户去抓一堆外站——那是不允许的。
 *
 * 真正会外抓的是悬停预取（见 `hoverPrefetch.ts` 的说明）。
 */
import { api, type ArticleContent } from '@/api'

import * as contentCache from './contentCache'

/** 首屏点击集中在最上面几条，取多了纯属浪费一次 SQLite 查询。 */
export const PREFETCH_LIMIT = 5

/** 不参与渲染的兜底延时：没有 requestIdleCallback 的浏览器（旧 Safari）用。 */
export const FALLBACK_DELAY_MS = 300

/**
 * 视图代次。
 *
 * 预取是异步的，用户在结果回来之前切了视图，这些结果就不该再写进缓存——
 * 否则下一个视图的第一屏会命中上一个视图的正文，看起来像串台。
 */
let generation = 0

export function cancelPrefetch(): void {
  generation += 1
  pending.clear()
}

/**
 * 已经排进队里、还没轮到取的 id。
 *
 * 列表会因为轮询、切视图、翻页连续重拉，每次都调一次 scheduleIdlePrefetch；
 * 光看缓存挡不住——第一次那批还堵在 idle 回调里没写进去，第二次就会重复请求。
 */
const pending = new Set<number>()

export interface PrefetchDeps {
  /** 取正文，默认走带 `local_only` 的真实接口。 */
  fetch?: (id: number) => Promise<ArticleContent | null>
  /** 排队等待空闲，默认 `requestIdleCallback` 退化为 setTimeout。 */
  whenIdle?: (task: () => void) => void
}

function defaultWhenIdle(task: () => void): void {
  const ric = (globalThis as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number })
    .requestIdleCallback
  if (typeof ric === 'function') {
    ric(task, { timeout: 1000 })
    return
  }
  setTimeout(task, FALLBACK_DELAY_MS)
}

/** 排一次空闲预取。重复调用安全：已在缓存里的条目会被跳过。 */
export function scheduleIdlePrefetch(ids: number[], deps: PrefetchDeps = {}): void {
  const target = ids
    .slice(0, PREFETCH_LIMIT)
    .filter((id) => !contentCache.has(id) && !pending.has(id))
  if (target.length === 0) return

  const fetchContent =
    deps.fetch ?? ((id: number) => api.articleContent(id, false, true).catch(() => null))
  const whenIdle = deps.whenIdle ?? defaultWhenIdle
  const mine = generation
  for (const id of target) pending.add(id)

  whenIdle(() => {
    void (async () => {
      // 串行：每次只是一次点查加消毒（3~4ms），并发省不下什么，
      // 反而会让切视图时留下一堆在途请求
      for (const id of target) {
        if (mine !== generation) return
        // 排队期间用户可能已经点开这篇，正文已进缓存，不必再问一次
        if (contentCache.has(id)) continue
        const content = await fetchContent(id)
        if (mine !== generation) return
        if (content?.available) contentCache.set(id, content)
      }
    })().finally(() => {
      for (const id of target) pending.delete(id)
    })
  })
}
