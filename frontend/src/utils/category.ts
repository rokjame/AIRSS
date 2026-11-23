import type { Subscription } from '@/api'

/**
 * 订阅源多级层级工具库：
 * 支持以「/」或「-」作为层级路径分隔符（如 "技术/AI" 或 "技术-AI"），
 * 严格限制最大层级深度为 5 级。
 */

export interface CategoryNode {
  id: string
  name: string
  fullPath: string
  level: number // 1 ~ 5
  count: number
  children: CategoryNode[]
}

export interface SubscriptionTreeNode {
  id: string
  name: string
  fullPath: string
  level: number // 1 ~ 5
  unreadCount: number
  feedCount: number
  /** 该节点下最靠前的订阅的 position；没有订阅时是 Infinity。排序用。 */
  position: number
  subs: Subscription[]
  children: SubscriptionTreeNode[]
}

export const MAX_CATEGORY_DEPTH = 5

/**
 * 将可能含有「/」或「-」的分隔路径统一解析为多级数组
 * 例如："技术/AI" -> ["技术", "AI"]
 * 例如："技术-AI-大模型" -> ["技术", "AI", "大模型"]
 */
export function splitCategoryPath(path: string): string[] {
  if (!path) return []
  // 统一用正斜杠或连字符切割，去除空白
  return path
    .trim()
    .split(/[/\\-]/)
    .map((s) => s.trim())
    .filter(Boolean)
}

/**
 * 校验分类深度是否在 5 级以内
 */
export function validateCategoryDepth(path: string): { valid: boolean; depth: number; error?: string } {
  const parts = splitCategoryPath(path)
  if (parts.length === 0) {
    return { valid: true, depth: 0 }
  }
  if (parts.length > MAX_CATEGORY_DEPTH) {
    return {
      valid: false,
      depth: parts.length,
      error: `分类层级最多支持 ${MAX_CATEGORY_DEPTH} 级，当前输入为 ${parts.length} 级（${parts.join(' > ')}）`,
    }
  }
  return { valid: true, depth: parts.length }
}

/**
 * 格式化分类为标准的规范化路径显示
 */
export function normalizeCategoryPath(path: string, separator = '/'): string {
  const parts = splitCategoryPath(path)
  return parts.slice(0, MAX_CATEGORY_DEPTH).join(separator)
}

/**
 * 将平铺的分类字符串列表及其计数，构建为多级树状结构 (最多 5 级)
 */
export function buildCategoryTree(
  categoryCounts: { category: string; count: number }[],
): CategoryNode[] {
  const rootNodes: CategoryNode[] = []

  function findOrCreateNode(
    nodes: CategoryNode[],
    part: string,
    fullPath: string,
    level: number,
  ): CategoryNode {
    let node = nodes.find((n) => n.name === part)
    if (!node) {
      node = {
        id: fullPath,
        name: part,
        fullPath,
        level,
        count: 0,
        children: [],
      }
      nodes.push(node)
    }
    return node
  }

  for (const item of categoryCounts) {
    const parts = splitCategoryPath(item.category).slice(0, MAX_CATEGORY_DEPTH)
    if (parts.length === 0) continue

    let currentLevelNodes = rootNodes
    let pathAcc = ''

    for (let i = 0; i < parts.length; i++) {
      const part = parts[i] || ''
      if (!part) continue
      pathAcc = i === 0 ? part : `${pathAcc}/${part}`
      const node = findOrCreateNode(currentLevelNodes, part, pathAcc, i + 1)
      node.count += item.count
      currentLevelNodes = node.children
    }
  }

  return rootNodes
}

/**
 * 将平铺的订阅源构建为多级树状结构，自动聚合各层级未读与订阅源统计 (最多 5 级)
 */
export function buildSubscriptionTree(
  subscriptions: Subscription[],
  unreadByFeed: Record<number, number> = {},
): {
  tree: SubscriptionTreeNode[]
  uncategorized: Subscription[]
} {
  const rootNodes: SubscriptionTreeNode[] = []
  const uncategorized: Subscription[] = []

  function findOrCreateNode(
    nodes: SubscriptionTreeNode[],
    part: string,
    fullPath: string,
    level: number,
  ): SubscriptionTreeNode {
    let node = nodes.find((n) => n.name === part)
    if (!node) {
      node = {
        id: fullPath,
        name: part,
        fullPath,
        level,
        unreadCount: 0,
        feedCount: 0,
        position: Number.POSITIVE_INFINITY,
        subs: [],
        children: [],
      }
      nodes.push(node)
    }
    return node
  }

  const list = Array.isArray(subscriptions) ? subscriptions : []
  for (const sub of list) {
    const rawCat = (sub.category || '').trim()
    if (!rawCat) {
      uncategorized.push(sub)
      continue
    }

    const parts = splitCategoryPath(rawCat).slice(0, MAX_CATEGORY_DEPTH)
    if (parts.length === 0) {
      uncategorized.push(sub)
      continue
    }

    let currentLevelNodes = rootNodes
    let pathAcc = ''

    for (let i = 0; i < parts.length; i++) {
      const part = parts[i] || ''
      if (!part) continue
      pathAcc = i === 0 ? part : `${pathAcc}/${part}`
      const node = findOrCreateNode(currentLevelNodes, part, pathAcc, i + 1)
      // 节点的顺序跟着它最靠前的源走：用户把某个源拖到最前面，
      // 它所在的分类也应该浮上去，否则拖了源却看不到视觉反馈。
      if (sub.position < node.position) node.position = sub.position
      if (i === parts.length - 1) {
        node.subs.push(sub)
      }
      currentLevelNodes = node.children
    }
  }

  function finalizeNode(node: SubscriptionTreeNode): void {
    for (const child of node.children) {
      finalizeNode(child)
    }
    const directUnread = node.subs.reduce(
      (sum, s) => sum + (unreadByFeed[s.feed_id] ?? s.unread_count ?? 0),
      0,
    )
    const childrenUnread = node.children.reduce((sum, c) => sum + c.unreadCount, 0)
    node.unreadCount = directUnread + childrenUnread

    const directFeeds = node.subs.length
    const childrenFeeds = node.children.reduce((sum, c) => sum + c.feedCount, 0)
    node.feedCount = directFeeds + childrenFeeds

    // 源按自己的 position 排。store 里的数组是接口返回的顺序，
    // 拖拽只改 position 字段不重排数组，不在这里排就跟不上。
    node.subs.sort((a, b) => a.position - b.position || a.feed_id - b.feed_id)
    node.children.sort(compareNodes)
  }

  rootNodes.sort(compareNodes)
  for (const root of rootNodes) {
    finalizeNode(root)
  }

  uncategorized.sort((a, b) => a.position - b.position || a.feed_id - b.feed_id)

  return { tree: rootNodes, uncategorized }
}

/**
 * 分类排序：先按 position，position 相同（例如都是空的分类）再按名字。
 *
 * 早先这里只按名字排，用户把源上移下移之后树纹丝不动，
 * 看起来像"排序功能坏了"——其实源顺序变了，只是分类顺序没跟着变。
 */
function compareNodes(a: SubscriptionTreeNode, b: SubscriptionTreeNode): number {
  if (a.position !== b.position) return a.position - b.position
  return a.name.localeCompare(b.name, 'zh-CN')
}
