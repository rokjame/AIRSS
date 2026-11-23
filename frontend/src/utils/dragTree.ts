/**
 * 树形拖拽排序：把「拖到哪」翻译成「每个源的新分类与新顺序」。
 *
 * 分类在这里不是实体，只是订阅行上的一个字符串路径，顺序也只能由源的
 * 位置推出来（见 utils/category.ts 的 compareNodes）。所以拖拽没法直接
 * 改「分类的顺序」，只能改源：把受影响的源重新排一遍、必要时改写分类
 * 路径，整体提交给后端（POST /api/subscriptions/layout，一个事务）。
 *
 * 这里全是纯函数，组件只负责 DOM 事件与视觉提示，方便单测。
 */

import type { Subscription } from '@/api'
import { MAX_CATEGORY_DEPTH, type SubscriptionTreeNode } from '@/utils/category'

export type DropZone = 'before' | 'inside' | 'after'

export type DragSource =
  | { kind: 'category'; path: string }
  | { kind: 'feed'; feedId: number }

export type DropTarget =
  | { kind: 'category'; path: string; zone: DropZone }
  | { kind: 'feed'; feedId: number; zone: 'before' | 'after' }

export interface LayoutItem {
  feed_id: number
  category: string
}

/**
 * 把树按视觉顺序拍平成「源 → 分类」列表，下标即新 position。
 *
 * 顺序要和组件渲染顺序一致：先本分类的直属源，再子分类（递归）。
 * 未分类的源排在整棵树之后。
 */
export function flattenTree(
  tree: SubscriptionTreeNode[],
  uncategorized: Subscription[] = [],
): LayoutItem[] {
  const out: LayoutItem[] = []
  const byPosition = (a: Subscription, b: Subscription): number =>
    a.position - b.position || a.feed_id - b.feed_id

  const walk = (nodes: SubscriptionTreeNode[]): void => {
    for (const node of nodes) {
      for (const sub of [...node.subs].sort(byPosition)) {
        out.push({ feed_id: sub.feed_id, category: node.fullPath })
      }
      walk(node.children)
    }
  }

  walk(tree)
  for (const sub of [...uncategorized].sort(byPosition)) {
    out.push({ feed_id: sub.feed_id, category: '' })
  }
  return out
}

/** 某个分类（含子分类）在拍平列表里占据的连续区间 [start, end)。 */
function segment(items: LayoutItem[], path: string): [number, number] {
  let start = -1
  let end = -1
  for (let i = 0; i < items.length; i++) {
    const category = items[i]?.category ?? ''
    if (category === path || category.startsWith(`${path}/`)) {
      if (start === -1) start = i
      end = i + 1
    }
  }
  return start === -1 ? [0, 0] : [start, end]
}

/** 直属该分类的源条数，用来算出「子分类之前」的插入点。 */
function directCount(items: LayoutItem[], path: string): number {
  return items.reduce((sum, item) => (item.category === path ? sum + 1 : sum), 0)
}

function depthOf(path: string): number {
  return path ? path.split('/').length : 0
}

function parentOf(path: string): string {
  const index = path.lastIndexOf('/')
  return index === -1 ? '' : path.slice(0, index)
}

function hasCategory(items: LayoutItem[], path: string): boolean {
  return items.some(
    (item) => item.category === path || item.category.startsWith(`${path}/`),
  )
}

/**
 * 算出拖拽后的完整顺序；`null` 表示这次拖动无效（原地、拖进自己的子孙、
 * 层级超限、同名分类冲突）。
 */
export function planMove(
  layout: LayoutItem[],
  source: DragSource,
  target: DropTarget,
): LayoutItem[] | null {
  if (source.kind === 'feed') {
    return target.kind === 'feed'
      ? moveFeedBesideFeed(layout, source.feedId, target)
      : moveFeedIntoCategory(layout, source.feedId, target.path)
  }
  return moveCategory(layout, source.path, target)
}

function moveFeedBesideFeed(
  layout: LayoutItem[],
  feedId: number,
  target: { feedId: number; zone: 'before' | 'after' },
): LayoutItem[] | null {
  if (feedId === target.feedId) return null
  const rest = layout.filter((item) => item.feed_id !== feedId)
  const anchorIndex = rest.findIndex((item) => item.feed_id === target.feedId)
  if (anchorIndex === -1) return null
  const anchor = rest[anchorIndex]!
  const insertAt = target.zone === 'before' ? anchorIndex : anchorIndex + 1
  const next = rest.slice()
  // 落到哪个源的旁边，就跟着那个源走：跨分类拖动时这就是「换分类」
  next.splice(insertAt, 0, { feed_id: feedId, category: anchor.category })
  return next
}

function moveFeedIntoCategory(
  layout: LayoutItem[],
  feedId: number,
  category: string,
): LayoutItem[] | null {
  const from = layout.findIndex((item) => item.feed_id === feedId)
  if (from === -1) return null
  if (depthOf(category) > MAX_CATEGORY_DEPTH) return null

  const rest = layout.filter((item) => item.feed_id !== feedId)

  // 「未分类」没有路径可查，直接排到最末——拖回未分类是最常用的取消归类动作
  if (!category) {
    return [...rest, { feed_id: feedId, category: '' }]
  }

  const [start, end] = segment(rest, category)
  // 落入一个在列表里找不到的分类：说明它没有源也不在树里
  if (start === end) return null

  // 排在直属源之后、子分类之前，与树里的渲染顺序一致
  const insertAt = start + directCount(rest, category)
  const next = rest.slice()
  next.splice(insertAt, 0, { feed_id: feedId, category })
  return next
}

function moveCategory(
  layout: LayoutItem[],
  path: string,
  target: DropTarget,
): LayoutItem[] | null {
  // 分类落到源行上没有明确语义（是当它的兄弟还是当它的子级？），不做
  if (target.kind === 'feed') return null
  if (target.path === path) return null
  // 拖进自己的子孙会把整段搬进它自己内部，树会消失
  if (target.path.startsWith(`${path}/`)) return null

  const [srcStart, srcEnd] = segment(layout, path)
  if (srcStart === srcEnd) return null
  const moving = layout.slice(srcStart, srcEnd)
  const rest = [...layout.slice(0, srcStart), ...layout.slice(srcEnd)]

  const name = path.split('/').pop() ?? path
  const nextPath =
    target.zone === 'inside'
      ? `${target.path}/${name}`
      : parentOf(target.path)
        ? `${parentOf(target.path)}/${name}`
        : name

  if (depthOf(nextPath) > MAX_CATEGORY_DEPTH) return null
  // 目标下已有同名分类：合并会让两批源混在一起，宁可不动
  if (hasCategory(rest, nextPath)) return null

  const rewritten = moving.map((item) => ({
    feed_id: item.feed_id,
    category:
      item.category === path ? nextPath : nextPath + item.category.slice(path.length),
  }))

  // 只看 nextPath 不够：搬过去的是整棵子树，最深的那个子分类才是真正的层数
  if (rewritten.some((item) => depthOf(item.category) > MAX_CATEGORY_DEPTH)) return null

  const [targetStart, targetEnd] = segment(rest, target.path)
  if (targetStart === targetEnd) return null

  const insertAt =
    target.zone === 'inside'
      ? targetStart + directCount(rest, target.path)
      : target.zone === 'before'
        ? targetStart
        : targetEnd

  return [...rest.slice(0, insertAt), ...rewritten, ...rest.slice(insertAt)]
}

/** 顺序与归属都没变就不用发请求。 */
export function sameLayout(a: LayoutItem[], b: LayoutItem[]): boolean {
  if (a.length !== b.length) return false
  return a.every((item, index) => {
    const other = b[index]
    return other?.feed_id === item.feed_id && other.category === item.category
  })
}

/**
 * 鼠标落在行内的哪一段。
 *
 * 只有分类行区分上中下三段（前面、成为子级、后面）；源行只有前后，
 * 因为「把源放进另一个源里面」没有意义。
 */
export function zoneAt(event: DragEvent, element: HTMLElement, allowInside: boolean): DropZone {
  const rect = element.getBoundingClientRect()
  const ratio = rect.height > 0 ? (event.clientY - rect.top) / rect.height : 0.5
  if (!allowInside) return ratio < 0.5 ? 'before' : 'after'
  if (ratio < 0.28) return 'before'
  if (ratio > 0.72) return 'after'
  return 'inside'
}
