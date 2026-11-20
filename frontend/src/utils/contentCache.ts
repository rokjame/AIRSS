/**
 * 正文缓存。
 *
 * 打开同一篇文章时本来每次都要走一遍 `/content` 请求，还会先清空正文显示骨架屏。
 * 这里按文章 id 记住已经取到的正文，命中时 `open()` 同步读到就能直接渲染。
 *
 * 用 Map 而不是普通对象：id 是数字，Map 的插入序就是访问序的基础，
 * 而每命中一次就删了重插，末尾自然是最久未用之外的「最近用过」。
 */
import type { ArticleContent } from '@/api'

/** 一页 50 条里用户实际会点到的不会太多；40 条约 900KB，够用且不至于让内存敏感。 */
export const CACHE_CAPACITY = 40

const store = new Map<number, ArticleContent>()

/** 取正文，命中同时把它移到最后（最近用过）。 */
export function get(id: number): ArticleContent | null {
  const hit = store.get(id)
  if (hit === undefined) return null
  store.delete(id)
  store.set(id, hit)
  return hit
}

export function has(id: number): boolean {
  return store.has(id)
}

/** 存正文。超容量时淘汰最久未用的一条（Map 的第一个）。 */
export function set(id: number, content: ArticleContent): void {
  store.delete(id)
  store.set(id, content)
  while (store.size > CACHE_CAPACITY) {
    const oldest = store.keys().next()
    if (oldest.done === true) break
    store.delete(oldest.value)
  }
}

/** 退出登录时调用：不能把上一个账号的正文留给下一个人看到。 */
export function clear(): void {
  store.clear()
}

/** 仅供测试：读当前条数。 */
export function size(): number {
  return store.size
}
