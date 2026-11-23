/**
 * 文章列表与订阅。
 *
 * 三条交互规则实现在这里（对应 spec 的阅读状态要求）：
 *
 * 1. **点击即已读，但留在原位**：标记已读后不立刻从列表里删掉，只是变灰。
 *    列表在用户眼皮底下跳动、让下一次点击落到别的文章上，是阅读器最烦人的问题。
 * 2. **离开视图才移除**：切换筛选、切换源或重新进入列表时，才把已读条目清掉。
 *    实现方式是 `pinned` 集合——重新拉取时，服务端不再返回的条目只要还在
 *    `pinned` 里就保留原位。
 * 3. **当前打开的文章会话内免疫**：轮询发现它已被别的设备标成已读时，
 *    不从列表移除（用户正在看它）。
 *
 * 轮询只读 `/api/changes` 的两个序号，序号变了才重新拉列表。每 5 秒拉一次
 * 完整列表在几百篇文章的实例上就是几十 MB/小时的流量。
 */

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { api, ApiError, type Article, type Subscription } from '@/api'
import { hoverReset } from '@/utils/hoverPrefetch'
import { cancelPrefetch, scheduleIdlePrefetch } from '@/utils/prefetch'
import { useSessionStore } from '@/stores/session'

export const FILTERS = ['unread', 'all', 'favorite', 'read_later'] as const
export type Filter = (typeof FILTERS)[number]

export const POLL_INTERVAL_MS = 5000

export const useFeedStore = defineStore('feed', () => {
  const session = useSessionStore()

  const subscriptions = ref<Subscription[]>([])
  const categories = ref<string[]>([])
  const unreadTotal = ref(0)
  const unreadByFeed = ref<Record<number, number>>({})

  const articles = ref<Article[]>([])
  const nextCursor = ref<string | null>(null)
  const hasMore = ref(false)
  const loading = ref(false)
  const loadingMore = ref(false)
  const error = ref('')

  /** all | feed | category */
  const scope = ref<'all' | 'feed' | 'category'>('all')
  const feedId = ref<number | null>(null)
  const category = ref('')
  const filter = ref<Filter>('unread')

  /**
   * 列表内字面搜索词。
   *
   * 它是一项筛选（与 scope/filter/tag 并列），不是独立页面：清空即回到
   * 原来的列表。搜索由服务端做（标题/译文标题/摘要/作者），前端只负责
   * 把词带上去并高亮命中片段。
   */
  const searchQuery = ref('')

  /**
   * 当前标签筛选。空串表示不按标签筛。
   *
   * 标签和 scope/filter/searchQuery 一样是「筛选」而不是导航：它与范围、
   * 过滤条件、搜索词都能叠加。点击列表卡片上的标签胶囊时设置，再次点击
   * 同一个标签或点列表头的「清除」回到无标签状态。
   */
  const tag = ref('')

  /** 已读但还没被移除的条目：离开视图时才真正清掉 */
  const pinned = ref<Set<number>>(new Set())
  /** 用户正在读的文章，轮询结果里已读也不移除 */
  const openArticleId = ref<number | null>(null)

  /** 上次看到的变更序号，用来判断要不要重新拉列表 */
  let lastArticleSeq = -1
  let lastUserSeq = -1
  let timer: number | null = null

  const currentFeed = computed<Subscription | null>(() =>
    feedId.value == null ? null : (subscriptions.value.find((s) => s.feed_id === feedId.value) ?? null),
  )

  const viewKey = computed(
    () =>
      `${scope.value}|${feedId.value ?? ''}|${category.value}|${filter.value}|${searchQuery.value}|${tag.value}`,
  )

  const title = computed(() => {
    if (scope.value === 'feed') return currentFeed.value?.feed.title ?? '订阅'
    if (scope.value === 'category') return category.value || '全部'
    if (filter.value === 'favorite') return '收藏'
    if (filter.value === 'read_later') return '稍后读'
    return '未读'
  })

  async function loadSubscriptions(): Promise<void> {
    try {
      const result = await api.subscriptions()
      subscriptions.value = result.subscriptions
      categories.value = result.categories
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
    }
  }

  async function loadCounts(): Promise<void> {
    try {
      const result = await api.counts()
      unreadTotal.value = result.total
      const byFeed: Record<number, number> = {}
      for (const item of result.feeds) byFeed[item.feed_id] = item.unread_count
      unreadByFeed.value = byFeed
      // 同步到订阅对象上，侧栏不必再查一次
      for (const sub of subscriptions.value) {
        sub.unread_count = byFeed[sub.feed_id] ?? 0
      }
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
    }
  }

  /**
   * 列表就位后顺手把最上面几条的正文搬进缓存。
   *
   * 只用 `local_only`：滚动列表不代表用户想读哪一篇，这里不能替他发起外站抓取。
   */
  function prefetch(ids: (number | null | undefined)[]): void {
    scheduleIdlePrefetch(ids.filter((id): id is number => typeof id === 'number'))
  }

  async function loadArticles(): Promise<void> {
    loading.value = true
    error.value = ''
    try {
      const page = await api.articles({
        scope: scope.value,
        feedId: feedId.value,
        category: category.value,
        filter: filter.value,
        q: searchQuery.value.trim() || undefined,
        tag: tag.value || undefined,
      })
      // 用现有列表做基底：`filter=unread` 时服务端不再返回已读条目，
      // 但刚点开过的几条要留在原位（见 merge 的说明），必须从这里传进去
      articles.value = merge(articles.value, page.articles)
      nextCursor.value = page.next_cursor
      hasMore.value = page.has_more
      prefetch(articles.value.map((item) => item.id))
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) {
        session.invalidate()
        return
      }
      error.value = exc instanceof ApiError ? exc.message : '加载失败'
    } finally {
      loading.value = false
    }
  }

  async function loadMore(): Promise<void> {
    if (!hasMore.value || loadingMore.value || !nextCursor.value) return
    loadingMore.value = true
    try {
      const page = await api.articles({
        scope: scope.value,
        feedId: feedId.value,
        category: category.value,
        filter: filter.value,
        cursor: nextCursor.value,
        q: searchQuery.value.trim() || undefined,
        tag: tag.value || undefined,
      })
      articles.value = appendPage(articles.value, page.articles)
      nextCursor.value = page.next_cursor
      hasMore.value = page.has_more
      // 往后翻时用户正在往下走，预热这一页刚进来的几条
      prefetch(page.articles.map((item) => item.id))
    } catch (exc) {
      error.value = exc instanceof ApiError ? exc.message : '加载失败'
    } finally {
      loadingMore.value = false
    }
  }

  /**
   * 把下一页接在列表末尾。
   *
   * 不能复用 merge：merge 是给「重新拉第一页」用的，它会把不在新结果里的
   * 旧条目丢掉，只剩 pinned 与正在读的那篇。往下加载时那等于把前三页全清了。
   * 这里只去重——服务端游标分页理论上不会重叠，但正在读的那篇被标已读后
   * 可能出现在下一页里，重复的 key 会让 Vue 报错。
   */
  function appendPage(existing: Article[], incoming: Article[]): Article[] {
    const seen = new Set(existing.map((item) => item.id))
    const added = incoming.filter((item) => item.id != null && !seen.has(item.id))
    return [...existing, ...added]
  }

  /**
   * 把服务端返回的一页合进现有列表。
   *
   * 服务端在 `filter=unread` 下不会再返回已读条目，但我们要让刚点过的
   * 那几条留在原位，所以从 `pinned` 里补回来。
   *
   * 位置不能让两拨各拼一半：服务端给的是「最新的 N 条未读」，
   * 本地的 pinned 里躺着更早读过、但用户还没离开视图的条目。之前是
   * 「新条目整块放顶部 + 保留条目接在后面」，只要第一页里出现一条比
   * pinned 更早的文章（比如已经翻过几页、或刚标读完一批），它就会被
   * 摆到那些旧条目上面，看起来就是「3 小时前的排在 1 分钟前的前面」。
   *
   * 现在把合并后的整体按 (published_at, id) 重新排一次：pinned 只是
   * 「还能留在列表里」，不再决定位置。同一秒内的多条按 id 倒序，
   * 与服务端的次级排序一致。
   */
  function merge(existing: Article[], incoming: Article[]): Article[] {
    const byId = new Map(incoming.map((item) => [item.id, item]))
    const kept: Article[] = []
    for (const item of existing) {
      const fresh = byId.get(item.id)
      if (fresh) {
        kept.push(fresh)
        byId.delete(item.id)
        continue
      }
      if (pinned.value.has(item.id) || item.id === openArticleId.value) {
        kept.push(item)
      }
    }
    const merged = [...byId.values(), ...kept]
    return sortByPublishedDesc(merged)
  }

  /**
   * 与服务端一致的倒序：先按发布时间，同一时刻按 id。
   *
   * 解析不出的时间戳当作最旧，不能退回按 id 比——那条 id 往往很大，
   * 会一路窜到列表最上面，把正常的时间顺序搅乱。
   */
  function sortByPublishedDesc(items: Article[]): Article[] {
    const stamp = (item: Article): number => {
      const value = Date.parse(item.published_at)
      return Number.isFinite(value) ? value : Number.NEGATIVE_INFINITY
    }
    return [...items].sort((a, b) => {
      const ta = stamp(a)
      const tb = stamp(b)
      if (ta !== tb) return tb - ta
      return b.id - a.id
    })
  }

  /** 换视图：清掉 pinned，从第一页重新拉 */
  async function setView(next: {
    scope?: 'all' | 'feed' | 'category'
    feedId?: number | null
    category?: string
    filter?: Filter
    query?: string
    tag?: string
  }): Promise<void> {
    const before = viewKey.value
    if (next.scope !== undefined) scope.value = next.scope
    if (next.feedId !== undefined) feedId.value = next.feedId
    if (next.category !== undefined) category.value = next.category
    if (next.filter !== undefined) filter.value = next.filter
    if (next.query !== undefined) searchQuery.value = next.query
    if (next.tag !== undefined) tag.value = next.tag
    if (before !== viewKey.value) {
      pinned.value = new Set()
      articles.value = []
      nextCursor.value = null
      hasMore.value = false
      // 旧视图的预取还没跑完就别写了，否则新视图第一屏会命中上一个视图的正文
      cancelPrefetch()
      hoverReset()
    }
    await loadArticles()
  }

  /**
   * 设置搜索词并重新拉列表。
   *
   * 与 setView 分开是因为调用方大多是「敲字」这个动作，不需要关心
   * scope/filter 的联动；内部仍走 setView，保证换词也清空 pinned。
   */
  async function search(query: string): Promise<void> {
    const next = query.trim()
    if (next === searchQuery.value) return
    await setView({ query: next })
  }

  async function refreshAll(): Promise<void> {
    await Promise.all([loadSubscriptions(), loadCounts(), loadArticles()])
  }

  /**
   * 手动触发订阅源刷新与 RSS 内容提取。
   * 根据当前选中的 scope（单个源、分类、或全部源）抓取。
   * 采用并发池限制并发数，防止海量源同时刷新造成连接队列阻塞超时。
   */
  async function refreshFeeds(): Promise<{ total: number; succeeded: number; failed: number; inserted: number }> {
    if (subscriptions.value.length === 0) {
      await loadSubscriptions()
    }

    let targets: number[] = []
    if (scope.value === 'feed' && feedId.value != null) {
      targets = [feedId.value]
    } else if (scope.value === 'category' && category.value) {
      targets = subscriptions.value
        .filter((s) => (s.category || '') === category.value)
        .map((s) => s.feed_id)
    } else {
      targets = subscriptions.value.map((s) => s.feed_id)
    }

    if (targets.length === 0) {
      await refreshAll()
      return { total: 0, succeeded: 0, failed: 0, inserted: 0 }
    }

    const CONCURRENCY = 5
    let succeeded = 0
    let failed = 0
    let inserted = 0
    let index = 0

    async function worker(): Promise<void> {
      while (index < targets.length) {
        const currentId = targets[index++]
        if (currentId == null) break
        try {
          const res = await api.refreshFeed(currentId)
          if (res.ok) {
            succeeded++
            if (res.inserted) inserted += res.inserted
          } else {
            failed++
          }
        } catch {
          failed++
        }
      }
    }

    const workers = Array.from({ length: Math.min(CONCURRENCY, targets.length) }, () => worker())
    await Promise.all(workers)

    await refreshAll()
    return { total: targets.length, succeeded, failed, inserted }
  }

  /**
   * 标记已读。不重新拉列表，只改本地状态并把条目钉住。
   */
  async function markRead(article: Article, read = true): Promise<void> {
    const before = article.is_read
    if (before === read) return

    // 未读的定义是「既没读、也没隐藏」：隐藏过的文章本来就不计入角标，
    // 给它标已读不能再减一次（服务端 set_state 用的是同一口径）。
    const affectsUnread = !article.is_hidden
    const beforeTotal = unreadTotal.value
    const beforeFeedCount = unreadByFeed.value[article.feed_id] ?? 0

    // 先改本地：网络往返期间界面就已经是已读样式
    article.is_read = read
    if (read) {
      pinned.value.add(article.id)
      if (affectsUnread) {
        unreadTotal.value = Math.max(0, beforeTotal - 1)
        unreadByFeed.value = {
          ...unreadByFeed.value,
          [article.feed_id]: Math.max(0, beforeFeedCount - 1),
        }
      }
    } else {
      pinned.value.delete(article.id)
      if (affectsUnread) {
        unreadTotal.value = beforeTotal + 1
        unreadByFeed.value = { ...unreadByFeed.value, [article.feed_id]: beforeFeedCount + 1 }
      }
    }

    try {
      await api.setState(article.id, { is_read: read })
    } catch (exc) {
      // 失败就回滚，别让界面显示一个服务端没有的状态
      article.is_read = before
      if (read) pinned.value.delete(article.id)
      else pinned.value.add(article.id)
      unreadTotal.value = beforeTotal
      unreadByFeed.value = { ...unreadByFeed.value, [article.feed_id]: beforeFeedCount }
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
      throw exc
    }
  }

  async function toggleFavorite(article: Article): Promise<void> {
    const before = article.is_favorite
    article.is_favorite = !before
    try {
      await api.setState(article.id, { is_favorite: !before })
      if (filter.value === 'favorite' && before) {
        // 在收藏视图里取消收藏：留在原位，下次进视图时才消失
        pinned.value.add(article.id)
      }
    } catch (exc) {
      article.is_favorite = before
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
      throw exc
    }
  }

  async function toggleReadLater(article: Article): Promise<void> {
    const before = article.is_read_later
    article.is_read_later = !before
    try {
      await api.setState(article.id, { is_read_later: !before })
      if (filter.value === 'read_later' && before) pinned.value.add(article.id)
    } catch (exc) {
      article.is_read_later = before
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
      throw exc
    }
  }

  async function hide(article: Article): Promise<void> {
    const index = articles.value.findIndex((item) => item.id === article.id)
    if (index >= 0) articles.value.splice(index, 1)

    // 未读定义为「既没读、也没隐藏」，隐藏一篇未读文章要同步减角标，
    // 否则侧栏数字要等下一次轮询才对齐（服务端已经在 set_state 里减了）。
    const wasUnread = !article.is_read && !article.is_hidden
    const beforeTotal = unreadTotal.value
    const beforeFeedCount = unreadByFeed.value[article.feed_id] ?? 0
    if (wasUnread) {
      unreadTotal.value = Math.max(0, unreadTotal.value - 1)
      unreadByFeed.value = {
        ...unreadByFeed.value,
        [article.feed_id]: Math.max(0, beforeFeedCount - 1),
      }
    }

    try {
      await api.setState(article.id, { is_hidden: true })
    } catch (exc) {
      unreadTotal.value = beforeTotal
      unreadByFeed.value = { ...unreadByFeed.value, [article.feed_id]: beforeFeedCount }
      await loadArticles()
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
      throw exc
    }
  }

  /**
   * 标记整个范围为已读。传 `bound` 时只处理锚点某一侧的文章
   * （列表右键的「此条以下全读 / 此条以上全读」）。
   */
  async function markAllRead(
    bound?: { articleId: number; direction: 'before' | 'after' },
  ): Promise<number> {
    const base =
      scope.value === 'feed' && feedId.value != null
        ? { scope: 'feed', feed_id: feedId.value }
        : scope.value === 'category'
          ? { scope: 'category', category: category.value }
          : { scope: 'all' }
    const payload: {
      scope: string
      feed_id?: number
      category?: string
      bound_article_id?: number
      bound_direction?: 'before' | 'after'
    } = { ...base }
    if (bound) {
      payload.bound_article_id = bound.articleId
      payload.bound_direction = bound.direction
    }
    const result = await api.markAllRead(payload)

    // 本地只在锚点同一侧改状态：另一侧的文章服务端没动，
    // 界面抢先标成已读会让用户以为全都读过了。
    const anchorIndex = bound ? articles.value.findIndex((item) => item.id === bound.articleId) : -1
    const targets =
      bound && anchorIndex >= 0
        ? bound.direction === 'before'
          ? articles.value.slice(anchorIndex)
          : articles.value.slice(0, anchorIndex + 1)
        : articles.value
    for (const article of targets) {
      if (!article.is_read) {
        article.is_read = true
        pinned.value.add(article.id)
      }
    }
    await loadCounts()
    await loadSubscriptions()
    return result.marked
  }

  async function subscribe(url: string, categoryName = ''): Promise<Subscription> {
    const created = await api.subscribe({ url, category: categoryName })
    await Promise.all([loadSubscriptions(), loadCounts()])
    return created
  }

  async function unsubscribe(id: number): Promise<void> {
    await api.unsubscribe(id)
    await Promise.all([loadSubscriptions(), loadCounts()])
    if (feedId.value === id) await setView({ scope: 'all', feedId: null })
  }

  /**
   * 拖拽排序落盘。
   *
   * 先按新布局改本地，避免松手后还要等一圈接口才看到位置变化；失败就
   * 重新拉一遍再抛出，由调用方决定怎么提示。`items` 的顺序就是新顺序，
   * 下标即 position。
   */
  async function applyLayout(items: { feed_id: number; category: string }[]): Promise<void> {
    const byId = new Map(items.map((item, index) => [item.feed_id, { item, index }]))
    subscriptions.value = subscriptions.value.map((sub) => {
      const next = byId.get(sub.feed_id)
      if (!next) return sub
      return { ...sub, category: next.item.category, position: next.index }
    })
    try {
      await api.applyLayout(items)
    } catch (err) {
      await loadSubscriptions()
      throw err
    }
  }

  /**
   * 轮询变更序号。页面不可见时完全不发请求——后台标签页每 5 秒
   * 吵一次服务器没有意义，手机上也费电。
   */
  async function poll(): Promise<void> {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    try {
      const changes = await api.changes()
      unreadTotal.value = changes.unread_total
      const first = lastArticleSeq < 0
      if (first || changes.article_seq !== lastArticleSeq || changes.user_seq !== lastUserSeq) {
        lastArticleSeq = changes.article_seq
        lastUserSeq = changes.user_seq
        if (!first) {
          // 序号变了才拉列表与计数，避免每 5 秒一次全量查询
          await Promise.all([loadArticles(), loadCounts(), loadSubscriptions()])
        }
      }
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) session.invalidate()
    }
  }

  function startPolling(): void {
    stopPolling()
    void poll()
    timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS)
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibility)
    }
  }

  function stopPolling(): void {
    if (timer != null) {
      window.clearInterval(timer)
      timer = null
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }

  function onVisibility(): void {
    // 回到前台立刻补一次，别让用户盯着过期的列表
    if (document.visibilityState === 'visible') void poll()
  }

  function reset(): void {
    stopPolling()
    subscriptions.value = []
    categories.value = []
    articles.value = []
    unreadTotal.value = 0
    unreadByFeed.value = {}
    pinned.value = new Set()
    searchQuery.value = ''
    tag.value = ''
    lastArticleSeq = -1
    lastUserSeq = -1
  }

  return {
    subscriptions,
    categories,
    unreadTotal,
    unreadByFeed,
    articles,
    nextCursor,
    hasMore,
    loading,
    loadingMore,
    error,
    scope,
    feedId,
    category,
    filter,
    searchQuery,
    tag,
    openArticleId,
    currentFeed,
    title,
    loadSubscriptions,
    loadCounts,
    loadArticles,
    loadMore,
    setView,
    search,
    refreshAll,
    refreshFeeds,
    markRead,
    toggleFavorite,
    toggleReadLater,
    hide,
    markAllRead,
    subscribe,
    unsubscribe,
    applyLayout,
    startPolling,
    stopPolling,
    poll,
    reset,
  }
})
