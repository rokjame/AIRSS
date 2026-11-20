/**
 * 悬停预取。
 *
 * 滚动列表只说明用户在浏览，鼠标停在某一行上才算「可能想读这篇」——
 * 所以这一层允许真正的外站抓取，但只在悬停满 150ms 之后。
 *
 * 三条约束（见 design.md）：
 * - 同时最多 2 个在途，其余的排队，避免一划而过把整屏都抓了；
 * - 超过 5s 的结果直接丢弃、不写缓存，否则用户点到时看到的还是空；
 * - 移开立刻撤销还没发出的请求。
 */
import { api, type ArticleContent } from '@/api'

import * as contentCache from './contentCache'

/** 停多久才算「想看」。太短会在一划而过时抓一堆，太长用户已经点开了。 */
export const HOVER_DELAY_MS = 150

/** 同时在途的上限。 */
export const MAX_INFLIGHT = 2

/** 超过这个时长就算放弃：结果不再写缓存，免得用户点到时还是空的。 */
export const HOVER_TIMEOUT_MS = 5000

export interface HoverDeps {
  fetch?: (id: number) => Promise<ArticleContent | null>
  delay?: number
  timeout?: number
}

interface State {
  timers: Map<number, ReturnType<typeof setTimeout>>
  inflight: Set<number>
  queue: number[]
  deps: HoverDeps
}

const state: State = {
  timers: new Map(),
  inflight: new Set(),
  queue: [],
  deps: {},
}

function resolveFetch(id: number): Promise<ArticleContent | null> {
  const fetchContent =
    state.deps.fetch ?? ((target: number) => api.articleContent(target).catch(() => null))
  return fetchContent(id)
}

/** 在超时之前没回来就当它不存在——不能把过期结果写进缓存。 */
function withTimeout(id: number, timeout: number): Promise<ArticleContent | null> {
  return new Promise((resolve) => {
    let settled = false
    const timer = setTimeout(() => {
      if (settled) return
      settled = true
      resolve(null)
    }, timeout)
    void resolveFetch(id).then((content) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve(content)
    })
  })
}

function pump(): void {
  const timeout = state.deps.timeout ?? HOVER_TIMEOUT_MS
  while (state.inflight.size < MAX_INFLIGHT && state.queue.length > 0) {
    const id = state.queue.shift()
    if (id === undefined) continue
    if (contentCache.has(id)) continue
    state.inflight.add(id)
    void withTimeout(id, timeout)
      .then((content) => {
        if (content?.available) contentCache.set(id, content)
      })
      .finally(() => {
        state.inflight.delete(id)
        pump()
      })
  }
}

/** 鼠标进入某一行：延时后入队。 */
export function hoverStart(id: number, deps: HoverDeps = {}): void {
  if (contentCache.has(id)) return
  if (state.timers.has(id) || state.queue.includes(id) || state.inflight.has(id)) return
  state.deps = deps
  const delay = deps.delay ?? HOVER_DELAY_MS
  const timer = setTimeout(() => {
    state.timers.delete(id)
    if (contentCache.has(id)) return
    state.queue.push(id)
    pump()
  }, delay)
  state.timers.set(id, timer)
}

/** 鼠标离开：还在等延时的直接撤销；已经在途的由它跑完（结果对缓存无害）。 */
export function hoverEnd(id: number): void {
  const timer = state.timers.get(id)
  if (timer !== undefined) {
    clearTimeout(timer)
    state.timers.delete(id)
  }
  const index = state.queue.indexOf(id)
  if (index >= 0) state.queue.splice(index, 1)
}

/** 换视图或登出时清空所有待办。 */
export function hoverReset(): void {
  for (const timer of state.timers.values()) clearTimeout(timer)
  state.timers.clear()
  state.queue = []
  state.inflight.clear()
  state.deps = {}
}
