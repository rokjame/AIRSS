/**
 * 列表内搜索的命中高亮。
 *
 * 为什么不用 `v-html`：搜索词来自用户输入，拼进 HTML 就有注入面。
 * 这里把文本切成片段数组交给模板渲染，`<mark>` 由 Vue 生成，
 * 用户输入永远只是文本节点。
 */

export interface Segment {
  text: string
  match: boolean
}

/** 单个字段最多切多少段命中——再多也看不出来，白白拖慢渲染 */
const MAX_SEGMENTS = 24

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * 按搜索词切分文本。
 *
 * 命中的 `text` 原文保留大小写（用户看到的是他自己的文本），
 * 但匹配本身不区分大小写——搜 "Anthropic" 时也该命中 "anthropic"。
 * 空查询返回单段，调用方可以无条件 `v-for`。
 */
export function highlightSegments(text: string, query: string): Segment[] {
  const needle = query.trim()
  if (!text) return []
  if (!needle) return [{ text, match: false }]

  const pattern = new RegExp(`(${escapeRegExp(needle)})`, 'gi')
  const parts = text.split(pattern)
  const segments: Segment[] = []
  let count = 0

  for (const part of parts) {
    if (!part) continue
    const matched = count < MAX_SEGMENTS && part.toLowerCase() === needle.toLowerCase()
    if (matched) count += 1
    segments.push({ text: part, match: matched })
  }

  return segments
}

/**
 * 摘要截断到命中位置附近。
 *
 * 搜索命中的词可能落在摘要第 400 字，而卡片只显示两行；
 * 直接显示开头等于让用户自己找。这里从命中处往前回退一个词边界，
 * 再把窗口拉到能覆盖命中点的位置。
 */
export function excerptAround(text: string, query: string, window = 140): string {
  const needle = query.trim()
  if (!needle || text.length <= window) return text

  const lower = text.toLowerCase()
  const index = lower.indexOf(needle.toLowerCase())
  if (index < 0) return text

  // 往前留一点上下文，再回退到最近的空格，避免从半个词开始
  const lead = Math.max(0, index - Math.floor(window / 3))
  let start = lead
  if (start > 0) {
    const space = text.lastIndexOf(' ', lead)
    if (space >= 0 && lead - space < 12) start = space + 1
  }

  const end = Math.min(text.length, start + window)
  const slice = text.slice(start, end)
  return `${start > 0 ? '…' : ''}${slice}${end < text.length ? '…' : ''}`
}
