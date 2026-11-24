<script setup lang="ts">
/**
 * 阅读视图：现代分栏文章列表 + 沉浸式正文。
 *
 * 桌面端为流体分栏架构，列表与正文并排展示；
 * 移动端为丝滑层级推入切换，由 `ui.mobileReading` 与历史记录状态无缝托管。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  MenuOutlined,
  CheckOutlined,
  ReadOutlined,
  BookOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
  ArrowLeftOutlined,
  CalendarOutlined,
  SearchOutlined,
  CloseOutlined,
} from '@ant-design/icons-vue'
import { message, Tooltip as ATooltip, Popover as APopover, DatePicker as ADatePicker } from 'ant-design-vue'

import { api, ApiError, type Article, type ArticleContent } from '@/api'
import ArticleList from '@/components/ArticleList.vue'
import ArticleReader from '@/components/ArticleReader.vue'
import ArticleToolbar from '@/components/ArticleToolbar.vue'
import PaneSplitter from '@/components/PaneSplitter.vue'
import ReadingCompassArt from '@/components/illustrations/ReadingCompassArt.vue'
import { useAssistantStore } from '@/stores/assistant'
import { useFeedStore, type Filter } from '@/stores/feed'
import { useSettingsStore } from '@/stores/settings'
import { useUiStore } from '@/stores/ui'
import { convertText } from '@/utils/chinese'
import { isLikelyExcerpt } from '@/utils/content'
import * as contentCache from '@/utils/contentCache'
import { readProgress, saveProgress } from '@/utils/readingProgress'

const props = defineProps<{ filter: Filter; articleId?: number }>()

const feeds = useFeedStore()
const assistant = useAssistantStore()
const settings = useSettingsStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()

const openArticle = ref<Article | null>(null)
const content = ref<ArticleContent | null>(null)
const contentLoading = ref(false)
const fetchingArticleId = ref<number | null>(null)
const readerScroll = ref<HTMLElement | null>(null)
const fetchingFullContent = computed(
  () => fetchingArticleId.value !== null && fetchingArticleId.value === openArticle.value?.id,
)

const showList = computed(() => !ui.isMobile || !ui.mobileReading)
const showReader = computed(() => !ui.isMobile || ui.mobileReading)

/**
 * 列表列宽度：手机上占满，桌面端永远是用户拖出来的宽度。
 *
 * 不管有没有打开文章都是这个宽度——否则「没选文章时列表铺满中栏」
 * 会让用户以为列表宽度调不了，也让切来切去时宽度跳变。
 */
const listStyle = computed(() => ({
  width: ui.isMobile ? undefined : `${ui.listWidth}px`,
}))

let articleInHistory = false

onMounted(async () => {
  await feeds.setView({ filter: props.filter, scope: feeds.scope })
  if (props.articleId) await open(props.articleId)
  window.addEventListener('keydown', onReaderKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onReaderKeydown)
  if (saveTimer) {
    clearTimeout(saveTimer)
    saveTimer = null
  }
  // 关掉页面也要记住读到哪儿，不能只依赖翻篇那一刻
  if (openArticle.value && scrollRatio.value != null) {
    saveProgress(openArticle.value.id, scrollRatio.value)
  }
  feeds.openArticleId = null
  ui.setReaderOpen(false)
})

// 阅读页里中栏永远是「列表 + 正文占位」并排两块，
// 宽度预算要同时容纳两栏，这个开关决定 store 按哪套门槛算各栏上限。
watch(
  () => ui.isMobile,
  (mobile) => ui.setReaderOpen(!mobile),
  { immediate: true },
)

watch(
  () => props.filter,
  async (next) => {
    await feeds.setView({ filter: next, scope: feeds.scope })
  },
)

watch(
  () => props.articleId,
  async (id) => {
    if (id) {
      await open(id)
      return
    }
    articleInHistory = false
    ui.mobileReading = false
    feeds.openArticleId = null
    openArticle.value = null
    content.value = null
  },
)

/**
 * 当前读到的比例（0~1）。
 *
 * null 表示「这篇还没量过」——正文可能还在路上。翻篇时据此决定要不要
 * 覆盖上一篇的记录：没量过就干脆不动，免得把好好的记录写成「读到开头」。
 */
const scrollRatio = ref<number | null>(null)
/** 正在按记忆恢复位置。这期间容器自己派发的 scroll 不能当成「用户读到这儿」。 */
let restoreUntil = 0
/** 需要恢复到的位置：文章 + 比例。等内容渲染完才有足够高度可滚。 */
let pendingRestore: { id: number; ratio: number } | null = null
/** 滚动落盘的节流计时器 */
let saveTimer: ReturnType<typeof setTimeout> | null = null

/**
 * 记下当前这篇读到哪儿。
 *
 * 比例按「可滚动高度」算，不是按总高度：容器底部最后那屏内容滚到顶时
 * scrollTop 就停住了，拿 scrollHeight 做分母会让每篇都差一屏。
 *
 * 滚动事件一秒几十次，每次都写 localStorage 就是主线程上的同步 IO。
 * 所以内存里的比例实时更新（翻篇、卸载时用它落盘），落盘本身节流。
 */
function captureProgress(): void {
  if (Date.now() < restoreUntil) return
  const el = readerScroll.value
  const id = openArticle.value?.id
  if (!el || id == null) return
  const span = el.scrollHeight - el.clientHeight
  if (span <= 0) return
  scrollRatio.value = el.scrollTop / span
  if (saveTimer) return
  saveTimer = setTimeout(() => {
    saveTimer = null
    const currentId = openArticle.value?.id
    if (currentId != null && scrollRatio.value != null) {
      saveProgress(currentId, scrollRatio.value)
    }
  }, 800)
}

/**
 * 把容器滚到记忆里的位置。
 *
 * 要反复试而不是滚一次就完：正文刚插入时高度只有骨架那么高，图片又是异步
 * 解码的，第一帧的 scrollHeight 往往比最终高度矮一截——按比例算出来的像素
 * 位置会明显偏上。所以每隔一小段重量一次，直到高度不再变化为止。
 *
 * 用 setTimeout 而不是 requestAnimationFrame：后台标签页、无头浏览器里
 * rAF 会被节流甚至完全不派发，恢复就再也不会发生。
 */
let restoreToken = 0

function applyPendingRestore(): void {
  const pending = pendingRestore
  const el = readerScroll.value
  if (!pending || !el || openArticle.value?.id !== pending.id) return

  restoreToken += 1
  const token = restoreToken
  let lastSpan = 0
  let attempts = 0
  const MAX_ATTEMPTS = 40 // 40 × 80ms ≈ 3.2s，够慢网络下把正文和图片都装进来

  const attempt = (): void => {
    if (token !== restoreToken) return // 被新的恢复取代了
    if (!pendingRestore || pendingRestore.id !== pending.id) return
    const node = readerScroll.value
    if (!node || openArticle.value?.id !== pending.id) return

    attempts += 1
    const span = node.scrollHeight - node.clientHeight
    if (span > 0) {
      node.scrollTop = pending.ratio * span
      scrollRatio.value = pending.ratio
      restoreUntil = Date.now() + 500
      // 高度还没定下来（还在长），下一拍再对一次
      if (span !== lastSpan && attempts < MAX_ATTEMPTS) {
        lastSpan = span
        window.setTimeout(attempt, 80)
        return
      }
    } else if (attempts < MAX_ATTEMPTS) {
      window.setTimeout(attempt, 80)
      return
    }
    if (pendingRestore?.id === pending.id) pendingRestore = null
  }
  attempt()
}

/**
 * 换一篇：先把上一篇读到哪儿记下来，再看这一篇有没有旧位置。
 *
 * 正文容器是同一个 div，Vue 只替换里面的内容，滚动位置会留在上一篇读到
 * 的地方——按 J 翻篇后正文从中段开始，看起来像丢了开头。所以没有旧位置的
 * 文章一律回到顶部；有旧位置的恢复过去，这期间的滚动不能反过来覆盖记忆。
 */
watch(
  () => openArticle.value?.id,
  (next, prev) => {
    if (saveTimer) {
      clearTimeout(saveTimer)
      saveTimer = null
    }
    // 上一篇量过才落盘：没量过说明它没渲染出高度，写进去只会是假的「读到开头」
    if (prev != null && scrollRatio.value != null) {
      saveProgress(prev, scrollRatio.value)
    }
    scrollRatio.value = null
    restoreUntil = 0
    pendingRestore = next == null ? null : { id: next, ratio: readProgress(next) ?? 0 }
    void nextTick(() => {
      if (pendingRestore && pendingRestore.ratio === 0) {
        pendingRestore = null
        if (readerScroll.value) readerScroll.value.scrollTop = 0
        return
      }
      applyPendingRestore()
    })
  },
)

/**
 * 内容到货后再恢复一次。
 *
 * 换篇时正文还在路上，容器里只有骨架或旧高度，按比例算出来的位置会落在
 * 半路。等 content 变了再试，那时高度才对得上。
 */
watch(
  () => content.value,
  () => {
    if (!pendingRestore) return
    void nextTick(() => {
      requestAnimationFrame(() => applyPendingRestore())
    })
  },
)

/**
 * 打开文章的代次。
 *
 * 取正文是异步的，用户在响应回来之前点了另一篇时，旧请求晚到的响应
 * 会把新文章的正文覆盖掉——缓存让「不清空 content」成了常态，这个窗口更容易撞上。
 * 每次 open 领一个号，回来时对不上就丢弃。
 */
let openSeq = 0

async function open(target: Article | number): Promise<void> {
  const seq = (openSeq += 1)
  let article = typeof target === 'number' ? feeds.articles.find((item) => item.id === target) : target
  // 缓存优先：命中就直接渲染，不清空正文也不进骨架屏——否则每次重开同一篇都像首读
  const cached = typeof target === 'number' ? contentCache.get(target) : contentCache.get(target.id)
  content.value = cached
  contentLoading.value = cached === null

  if (!article && typeof target === 'number') {
    try {
      const detail = await api.article(target)
      if (seq !== openSeq) return
      article = detail
      if (detail.content && !content.value) {
        content.value = detail.content
        if (detail.content.available) contentCache.set(detail.id, detail.content)
        contentLoading.value = false
      }
    } catch (exc) {
      if (seq !== openSeq) return
      if (exc instanceof ApiError && exc.status === 401) return
      contentLoading.value = false
      return
    }
  }

  if (seq !== openSeq) return
  if (!article) {
    contentLoading.value = false
    return
  }

  applyArticle(article, content.value)
  if (ui.isMobile) ui.mobileReading = true

  // 已读标记与正文没有数据依赖，不必串行等待；失败也不该拦住阅读
  void feeds.markRead(article, true).catch(() => undefined)

  try {
    if (!content.value) {
      const fetched = await api.articleContent(article.id)
      // 晚到的响应不能盖掉用户已经切过去的那篇
      if (seq !== openSeq) return
      content.value = fetched
      if (fetched?.available) contentCache.set(article.id, fetched)
    }
    if (
      settings.autoFetchFullText &&
      article.url &&
      isLikelyExcerpt(content.value, article)
    ) {
      void handleFetchFullContent(true)
    }
  } catch (exc) {
    if (seq !== openSeq) return
    if (exc instanceof ApiError && exc.status === 401) return
    const reason = exc instanceof ApiError ? exc.message : '网络错误'
    // 不要把这个错误拼成 HTML 塞进 content.html：ArticleReader 用 v-html 渲染
    // 正文，任何来自响应体的字符串都会当成标记执行。错误交给 error 字段，
    // 由空状态那块以文本方式显示。
    content.value = {
      available: false,
      html: '',
      text: '',
      source: 'error',
      fetched_at: '',
      error: `无法加载文章正文：${reason}`,
    }
  } finally {
    contentLoading.value = false
  }
}

export type DateFilterOption = 'all' | 'today' | '3d' | '7d' | '30d' | 'custom'
const dateFilter = ref<DateFilterOption>('all')
const customDate = ref<string>('')
const datePopoverOpen = ref(false)

function stripTags(html?: string | null): string {
  if (!html) return ''
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
}

function matchesDate(publishedAt: string): boolean {
  if (dateFilter.value === 'all') return true
  const pub = new Date(publishedAt).getTime()
  if (Number.isNaN(pub)) return true
  const now = Date.now()
  const todayStart = new Date()
  todayStart.setHours(0, 0, 0, 0)

  if (dateFilter.value === 'today') {
    return pub >= todayStart.getTime()
  }
  if (dateFilter.value === '3d') {
    return pub >= now - 3 * 86_400_000
  }
  if (dateFilter.value === '7d') {
    return pub >= now - 7 * 86_400_000
  }
  if (dateFilter.value === '30d') {
    return pub >= now - 30 * 86_400_000
  }
  if (dateFilter.value === 'custom' && customDate.value) {
    const parts = customDate.value.split('-').map(Number)
    if (parts.length === 3 && parts[0] && parts[1] && parts[2]) {
      const start = new Date(parts[0], parts[1] - 1, parts[2]).getTime()
      const end = start + 86_400_000
      return pub >= start && pub < end
    }
  }
  return true
}

const filteredArticles = computed(() => {
  if (dateFilter.value === 'all') return feeds.articles
  return feeds.articles.filter((a) => matchesDate(a.published_at))
})

/**
 * 上下篇导航。
 *
 * 位置一律按 filteredArticles 算，不按 feeds.articles：列表显示的是过滤后的
 * 结果，用户按「下一篇」期望走到眼前这条链上的下一篇，而不是某个被日期筛掉的、
 * 看不见的条目。找不到（直接打开分享链接、文章不在当前筛选里）返回 -1，
 * 这时两个方向都禁用——按「列表顺序」翻页的前提是它真在这份列表里。
 */
const currentIndex = computed(() => {
  const id = openArticle.value?.id
  if (id == null) return -1
  return filteredArticles.value.findIndex((item) => item.id === id)
})

/** 上一篇 = 列表里更靠上（更新）的一篇 */
const hasPrevious = computed(() => currentIndex.value > 0)

/**
 * 还能不能往下走。索引已到列表末尾但服务端还有下一页时也算「有」——
 * 那正是跨分页导航要解决的问题，否则用户在第 50 条上就永远按不动「下一篇」。
 */
const hasNext = computed(() => {
  if (currentIndex.value < 0) return false
  if (currentIndex.value < filteredArticles.value.length - 1) return true
  return feeds.hasMore
})

/** 一次翻篇还在路上。挡住连点，也挡住按住 J 一口气跑掉十几篇。 */
const navigating = ref(false)

/**
 * 沿列表挪一篇。
 *
 * 跨分页时先 loadMore 再重新定位：加载是异步的，位置会变，
 * 不能拿加载前的索引直接 +1。只重试一次——loadMore 失败或返回空页时
 * 再循环就变成无限请求了。
 */
async function navigateBy(step: -1 | 1): Promise<void> {
  if (navigating.value || !openArticle.value) return
  navigating.value = true
  try {
    let index = currentIndex.value
    if (index < 0) return
    if (step === 1 && index >= filteredArticles.value.length - 1) {
      if (!feeds.hasMore) return
      const before = feeds.articles.length
      await feeds.loadMore()
      if (feeds.articles.length === before) return
      index = currentIndex.value
      if (index < 0 || index >= filteredArticles.value.length - 1) return
    }
    const target = filteredArticles.value[index + step]
    if (!target) return
    await open(target)
  } finally {
    navigating.value = false
  }
}

function goPrevious(): void {
  void navigateBy(-1)
}

function goNext(): void {
  void navigateBy(1)
}

const KEY_STEP: Record<string, 1 | -1> = { j: 1, k: -1 }

/**
 * 单键操作。
 *
 * 取自 fluent-reader：读完一篇后手不离键盘就能收藏、隐藏、开原文。
 * 这里比它多一个 `t`（稍后读），因为稍后读是 AIRSS 的一等状态；
 * 它用 `s` 收藏、`h` 隐藏、`b` 开原文——键位沿用，肌肉记忆能带过来。
 */
const KEY_ACTIONS: Record<string, (article: Article) => void> = {
  m: (article) => void toggleRead(article),
  s: (article) => void toggleFavorite(article),
  t: (article) => void toggleReadLater(article),
  h: (article) => void hideArticle(article),
  b: (article) => {
    if (article.url) window.open(article.url, '_blank', 'noopener,noreferrer')
  },
}

async function toggleRead(article: Article): Promise<void> {
  try {
    await feeds.markRead(article, !article.is_read)
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '操作失败')
  }
}

async function toggleFavorite(article: Article): Promise<void> {
  try {
    await feeds.toggleFavorite(article)
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '操作失败')
  }
}

async function toggleReadLater(article: Article): Promise<void> {
  try {
    await feeds.toggleReadLater(article)
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '操作失败')
  }
}

/**
 * 隐藏后就地从列表里拿掉了，正文还开着会读一篇用户已经说「不看了」的文章。
 * 所以隐藏成功紧接着往下翻一篇（没有下一篇就退回列表）。
 *
 * 目标必须在 hide 之前算：hide 把这篇文章从列表里摘掉之后，currentIndex
 * 找不到它（返回 -1），那时再调 navigateBy 会直接返回，页面停在原地。
 */
async function hideArticle(article: Article): Promise<void> {
  const index = currentIndex.value
  const target =
    index >= 0
      ? (filteredArticles.value[index + 1] ?? filteredArticles.value[index - 1] ?? null)
      : null
  try {
    await feeds.hide(article)
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '操作失败')
    return
  }
  if (target) await open(target)
  else back()
}

/**
 * 键盘上下篇与单键操作。
 *
 * 只在正文打开、焦点不在输入控件里时生效——用户在搜索框里敲 j，
 * 想打的是字母而不是翻页。Ctrl/Meta/Alt 组合一律放行，别抢浏览器快捷键。
 */
function onReaderKeydown(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return
  const article = openArticle.value
  if (!article) return
  const key = event.key.toLowerCase()
  const target = event.target as HTMLElement | null
  if (target) {
    const tag = target.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable) return
  }

  const step = KEY_STEP[key]
  if (step !== undefined) {
    event.preventDefault()
    void navigateBy(step)
    return
  }

  const action = KEY_ACTIONS[key]
  if (action) {
    event.preventDefault()
    action(article)
  }
}

async function handleFetchFullContent(silent: boolean = false): Promise<void> {
  const current = openArticle.value
  if (!current?.id || fetchingArticleId.value === current.id) return
  const currentId = current.id
  fetchingArticleId.value = currentId
  try {
    const prevTextLen = (content.value?.text || stripTags(content.value?.html)).length
    const updated = await api.fetchArticleFullContent(currentId)
    if (updated.available) contentCache.set(currentId, updated)
    if (openArticle.value?.id === currentId) {
      content.value = updated
      if (updated.error) {
        if (!silent) message.warning(`正文提取提示：${updated.error}`)
      } else {
        const newTextLen = (updated.text || stripTags(updated.html)).length
        if (!silent) {
          if (newTextLen > prevTextLen + 80 || newTextLen >= 300) {
            message.success('已成功提取原网页图文全文')
          } else {
            message.info('原网页仅包含简要内容或受防爬保护，已为您保留当前图文')
          }
        }
      }
    }
  } catch (err) {
    if (openArticle.value?.id === currentId && !silent) {
      message.error(err instanceof ApiError ? err.message : '提取原网页全文失败，请稍后重试')
    }
  } finally {
    if (fetchingArticleId.value === currentId) {
      fetchingArticleId.value = null
    }
  }
}

/**
 * 正文里有图片加载失败（目前只会由 Telegram 的限时签名图触发）。
 *
 * 图片地址本身修不了，但重新解析原帖能拿到新签发的地址，所以这里就是
 * 静默地走一遍全文重抓。静默的原因：用户并没有点任何按钮，弹「已成功
 * 提取全文」会显得莫名其妙；重抓失败也保持原样，不打断阅读。
 */
function handleRepairImages(): void {
  void handleFetchFullContent(true)
}

function applyArticle(article: Article, directContent: ArticleContent | null): void {
  openArticle.value = article
  feeds.openArticleId = article.id
  if (directContent) content.value = directContent

  assistant.setContext('article')
  assistant.setArticle(article.id)

  if (route.params.articleId !== String(article.id)) {
    articleInHistory = true
    void router.push({
      name: route.name ?? 'unread',
      params: { ...route.params, articleId: article.id },
    })
  }
}

function back(): void {
  ui.mobileReading = false
  if (articleInHistory && window.history.length > 1) {
    router.back()
    return
  }
  void router.push({ name: route.name ?? 'unread', params: {} })
}

const rawListTitle = computed(() => {
  if (feeds.scope === 'feed') {
    return feeds.currentFeed?.custom_title || feeds.currentFeed?.feed.title || '指定频道'
  }
  if (feeds.scope === 'category') return feeds.category || '指定分类'
  return '全部文章'
})

const listTitle = computed(() => convertText(rawListTitle.value, settings.chineseVariant))

const filters: { key: Filter; label: string }[] = [
  { key: 'unread', label: '未读' },
  { key: 'all', label: '全部' },
  { key: 'favorite', label: '收藏' },
  { key: 'read_later', label: '稍后' },
]

const activeFilterIndex = computed(() => {
  const idx = filters.findIndex((f) => f.key === props.filter)
  return idx >= 0 ? idx : 0
})

const gliderStyle = computed(() => ({
  transform: `translateX(${activeFilterIndex.value * 100}%)`,
}))

async function switchFilter(next: Filter): Promise<void> {
  const routeName =
    next === 'unread'
      ? 'unread'
      : next === 'all'
        ? 'all'
        : next === 'favorite'
          ? 'favorites'
          : 'read-later'
  await router.push({ name: routeName })
}

const refreshing = ref(false)

/**
 * 列表内搜索。
 *
 * 输入防抖 300ms：每敲一个字都发一次请求，在中文输入法下会打出
 * 「w」「we」「wen」三个必然无结果的中间态，列表闪三次。
 * 清空按钮走同一条路径，保证「清空 = 回到原列表」。
 */
const searchInput = ref(feeds.searchQuery)
const searchOpen = ref(false)
let searchTimer: number | null = null

function onSearchInput(): void {
  if (searchTimer !== null) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    searchTimer = null
    void feeds.search(searchInput.value)
  }, 300)
}

function clearSearch(): void {
  if (searchTimer !== null) {
    window.clearTimeout(searchTimer)
    searchTimer = null
  }
  searchInput.value = ''
  void feeds.search('')
}

function toggleSearch(): void {
  searchOpen.value = !searchOpen.value
  // 收起面板时把搜索一起清掉：留着词但看不见输入框，
  // 列表会一直少一截，用户找不到原因
  if (!searchOpen.value && searchInput.value) clearSearch()
}

onBeforeUnmount(() => {
  if (searchTimer !== null) window.clearTimeout(searchTimer)
})

// 列表空状态里的「清空搜索」、store.reset() 都会直接改 store，
// 输入框得跟上，否则框里还留着已经失效的词
watch(
  () => feeds.searchQuery,
  (next) => {
    if (next !== searchInput.value.trim()) searchInput.value = next
  },
)

async function handleRefresh(): Promise<void> {
  if (refreshing.value) return
  refreshing.value = true
  const hide = message.loading('正在刷新订阅源与提取文章…', 0)
  try {
    const outcome = await feeds.refreshFeeds()
    hide()
    if (outcome.total === 0) {
      message.info('暂无订阅源可刷新')
    } else if (outcome.failed > 0 && outcome.succeeded === 0) {
      message.error(`刷新失败（${outcome.failed} 个源网络超时或无法连接）`)
    } else if (outcome.failed > 0) {
      message.warning(`刷新完成：${outcome.succeeded} 个更新成功，${outcome.failed} 个失败`)
    } else if (outcome.inserted > 0) {
      message.success(`刷新成功，已获取 ${outcome.inserted} 篇新文章`)
    } else {
      message.success('已刷新并提取最新文章')
    }
  } catch (exc) {
    hide()
    message.error(exc instanceof ApiError ? exc.message : '刷新订阅源失败')
  } finally {
    refreshing.value = false
  }
}

async function markAll(): Promise<void> {
  const count = await feeds.markAllRead()
  if (count > 0) {
    message.success(`已将 ${count} 篇文章标记为已读`)
  } else {
    message.info('当前没有未读文章')
  }
}

function toggleAssistant(): void {
  if (ui.isMobile) {
    ui.assistantOpen = !ui.assistantOpen
    return
  }
  ui.toggleRight()
  if (!ui.rightCollapsed) {
    message.success('已展开 AI 伴读助手')
  } else {
    message.info('已收起 AI 伴读助手')
  }
}
</script>

<template>
  <div class="flex h-full min-h-0 bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <!-- 文章列表列：宽度由用户拖拽决定，与是否打开文章无关 -->
    <section
      v-if="showList"
      class="relative flex min-w-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]"
      :class="ui.isMobile ? 'w-full' : 'shrink-0'"
      :style="listStyle"
    >
      <!--
        列表头部：采用现代 Single-Baseline 规范，首行严格统一为全站基准线 h-14 (56px)。
        下方四段筛选条作为列表的二级吸顶状态工具栏，保证多栏顶边线绝对水平对齐。
      -->
      <header class="@container flex flex-col shrink-0 bg-[var(--bg-surface-raised)]">
        <!-- 标题行：高度严格统一为全站基准线 h-14 (56px)，底部分割线与全站水平对齐 -->
        <div class="flex h-14 items-center justify-between gap-2 px-3 border-b border-[var(--border-subtle)]">
          <!-- 左侧：汉堡按钮/展开按钮 + 图标徽章 + 标题层级 -->
          <div class="flex min-w-0 items-center gap-2">
            <!-- 移动端汉堡切换抽屉（桌面端折叠展开由侧栏自身统一控制，避免重复按钮并排） -->
            <a-tooltip v-if="ui.isMobile" title="打开导航">
              <button
                class="flex size-7 shrink-0 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] active:scale-95 spring-transition cursor-pointer"
                aria-label="打开导航"
                data-testid="toggle-left"
                @click="ui.toggleLeft()"
              >
                <MenuOutlined class="text-sm" />
              </button>
            </a-tooltip>

            <!-- 线性图标标记 -->
            <div class="size-6 rounded-lg bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-xs shrink-0">
              <ReadOutlined />
            </div>

            <h2 class="truncate text-sm font-bold tracking-tight text-[var(--text-primary)]">
              {{ listTitle }}
            </h2>
            <span class="shrink-0 rounded-full px-1.5 py-0.2 text-[10px] font-semibold tabular-nums bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)]">
              {{ dateFilter !== 'all' ? `${filteredArticles.length}/${feeds.articles.length}` : feeds.articles.length }}
            </span>
          </div>

          <!-- 右侧：紧凑图标操作与日期过滤 -->
          <div class="flex shrink-0 items-center gap-1.5">
            <!-- 列表内搜索 -->
            <a-tooltip :title="searchOpen ? '收起搜索' : '在标题与摘要里搜索'">
              <button
                type="button"
                class="inline-flex h-7.5 items-center justify-center gap-1 rounded-lg border px-2 text-xs spring-transition cursor-pointer"
                :class="
                  searchOpen || feeds.searchQuery
                    ? 'border-[var(--primary-color)]/60 bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold shadow-2xs'
                    : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5'
                "
                data-testid="toggle-search"
                @click="toggleSearch"
              >
                <SearchOutlined class="text-xs" />
                <span class="hidden @xl:inline text-xs font-medium">搜索</span>
              </button>
            </a-tooltip>

            <!-- 日期与时间过滤器 -->
            <a-popover v-model:open="datePopoverOpen" trigger="click" placement="bottomRight" :overlay-inner-style="{ padding: '12px', borderRadius: '14px' }">
              <template #content>
                <div class="w-64 space-y-3 text-xs select-none">
                  <div class="flex items-center justify-between font-semibold text-[var(--text-primary)] border-b border-[var(--border-subtle)] pb-2">
                    <span class="flex items-center gap-1.5">
                      <CalendarOutlined class="text-[var(--primary-color)]" />
                      <span>发布日期与时间过滤</span>
                    </span>
                    <button
                      v-if="dateFilter !== 'all'"
                      type="button"
                      class="text-[11px] text-[var(--primary-color)] hover:underline cursor-pointer"
                      @click="dateFilter = 'all'; customDate = ''; datePopoverOpen = false"
                    >
                      重置全部
                    </button>
                  </div>

                  <!-- 预设时间快捷选项 -->
                  <div class="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      class="px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer text-center"
                      :class="dateFilter === 'all' ? 'bg-[var(--primary-color)] text-white shadow-2xs font-semibold' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-raised)]'"
                      @click="dateFilter = 'all'; customDate = ''; datePopoverOpen = false"
                    >
                      不限时间
                    </button>
                    <button
                      type="button"
                      class="px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer text-center"
                      :class="dateFilter === 'today' ? 'bg-[var(--primary-color)] text-white shadow-2xs font-semibold' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-raised)]'"
                      @click="dateFilter = 'today'; datePopoverOpen = false"
                    >
                      今天
                    </button>
                    <button
                      type="button"
                      class="px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer text-center"
                      :class="dateFilter === '3d' ? 'bg-[var(--primary-color)] text-white shadow-2xs font-semibold' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-raised)]'"
                      @click="dateFilter = '3d'; datePopoverOpen = false"
                    >
                      最近 3 天
                    </button>
                    <button
                      type="button"
                      class="px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer text-center"
                      :class="dateFilter === '7d' ? 'bg-[var(--primary-color)] text-white shadow-2xs font-semibold' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-raised)]'"
                      @click="dateFilter = '7d'; datePopoverOpen = false"
                    >
                      最近 7 天
                    </button>
                    <button
                      type="button"
                      class="col-span-2 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer text-center"
                      :class="dateFilter === '30d' ? 'bg-[var(--primary-color)] text-white shadow-2xs font-semibold' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-raised)]'"
                      @click="dateFilter = '30d'; datePopoverOpen = false"
                    >
                      最近 30 天
                    </button>
                  </div>

                  <!-- 指定具体日期 (采用与界面风格完全契合的 Ant Design 日历组件) -->
                  <div class="pt-2 border-t border-[var(--border-subtle)] space-y-1.5">
                    <span class="text-[11px] text-[var(--text-muted)] font-medium">指定具体发布日期</span>
                    <a-date-picker
                      v-model:value="customDate"
                      value-format="YYYY-MM-DD"
                      placeholder="选择具体日期"
                      class="w-full text-xs"
                      @change="(val: any) => { if (val) { dateFilter = 'custom'; customDate = String(val); } else { dateFilter = 'all'; customDate = ''; } datePopoverOpen = false }"
                    />
                  </div>
                </div>
              </template>
              <a-tooltip :title="dateFilter !== 'all' ? '当前已按日期过滤（点击修改）' : '按文章发布日期/时间过滤'">
                <button
                  type="button"
                  class="inline-flex h-7.5 items-center justify-center gap-1 rounded-lg border px-2 text-xs spring-transition cursor-pointer"
                  :class="
                    dateFilter !== 'all'
                      ? 'border-[var(--primary-color)]/60 bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold shadow-2xs'
                      : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5'
                  "
                  data-testid="filter-date-btn"
                >
                  <CalendarOutlined class="text-xs" />
                  <span class="hidden @xl:inline text-xs font-medium">
                    {{ dateFilter === 'today' ? '今天' : dateFilter === '3d' ? '近3天' : dateFilter === '7d' ? '近7天' : dateFilter === '30d' ? '近30天' : dateFilter === 'custom' && customDate ? customDate : '日期' }}
                  </span>
                </button>
              </a-tooltip>
            </a-popover>

            <!-- 刷新订阅源提取最新文章 -->
            <a-tooltip title="刷新订阅源提取最新文章">
              <button
                type="button"
                class="inline-flex h-7.5 items-center justify-center gap-1.5 rounded-lg border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5 spring-transition cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                data-testid="refresh-feeds"
                :disabled="refreshing"
                @click="handleRefresh"
              >
                <ReloadOutlined class="text-xs" :class="{ 'animate-spin': refreshing }" />
                <span class="hidden @2xl:inline text-xs font-medium">{{ refreshing ? '刷新中…' : '刷新' }}</span>
              </button>
            </a-tooltip>

            <!-- 全部已读 -->
            <a-tooltip title="将当前列表所有文章标为已读">
              <button
                type="button"
                class="inline-flex h-7.5 items-center justify-center gap-1.5 rounded-lg border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5 spring-transition cursor-pointer"
                data-testid="mark-all-read"
                @click="markAll"
              >
                <CheckOutlined class="text-xs" />
                <span class="hidden @2xl:inline text-xs font-medium">全部已读</span>
              </button>
            </a-tooltip>
          </div>
        </div>

        <!-- 文章列表二级吸顶状态工具栏：四段等分筛选条，与顶栏 56px 明确解耦 -->
        <div class="px-3 py-2 border-b border-[var(--border-subtle)]/70 bg-[var(--bg-surface-sunken)]/40 shrink-0">
          <div class="relative flex items-center rounded-lg bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] p-0.5">
            <div
              class="absolute top-0.5 bottom-0.5 left-0.5 w-[calc((100%-4px)/4)] rounded-md bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] shadow-xs transition-transform duration-300 ease-[var(--ease-out)]"
              :style="gliderStyle"
            />
            <button
              v-for="item in filters"
              :key="item.key"
              type="button"
              class="relative z-10 flex-1 py-1 text-xs text-center font-medium transition-colors cursor-pointer select-none active:scale-95"
              :class="
                props.filter === item.key
                  ? 'text-[var(--primary-color)] font-bold'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              "
              :data-testid="`filter-${item.key}`"
              @click="switchFilter(item.key)"
            >
              {{ item.label }}
            </button>
          </div>
        </div>

        <!-- 标签筛选态：只在按标签筛时出现，否则白占一行高度 -->
        <div
          v-if="feeds.tag"
          class="flex items-center gap-2 px-3 py-1.5 border-b border-[var(--border-subtle)]/70 bg-[color-mix(in_srgb,var(--primary-color)_6%,var(--bg-surface))] shrink-0"
          data-testid="tag-filter-bar"
        >
          <span class="shrink-0 text-[11px] text-[var(--text-muted)]">标签</span>
          <span
            class="min-w-0 truncate rounded px-1.5 py-0.5 text-[11px] font-semibold bg-[color-mix(in_srgb,var(--primary-color)_16%,transparent)] text-[var(--primary-color)]"
            :title="feeds.tag"
          >
            {{ feeds.tag }}
          </span>
          <span class="shrink-0 text-[11px] text-[var(--text-muted)]">{{ feeds.articles.length }} 篇</span>
          <button
            type="button"
            class="ml-auto shrink-0 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:bg-[var(--primary-color)]/8 transition-colors cursor-pointer"
            data-testid="clear-tag-filter"
            @click="feeds.setView({ tag: '' })"
          >
            <CloseOutlined class="text-[10px]" />
            清除
          </button>
        </div>

        <!-- 搜索输入行：默认收起，避免常驻挤占列表高度 -->
        <div
          v-if="searchOpen"
          class="px-3 py-2 border-b border-[var(--border-subtle)]/70 bg-[var(--bg-surface)] shrink-0"
          data-testid="search-bar"
        >
          <div class="relative flex items-center">
            <SearchOutlined class="pointer-events-none absolute left-2.5 text-xs text-[var(--text-muted)]" />
            <input
              v-model="searchInput"
              type="search"
              class="w-full h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] pl-7 pr-7 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] outline-none focus:border-[var(--primary-color)]/50 focus:bg-[var(--bg-surface-raised)] transition-colors"
              placeholder="搜索标题、摘要、作者"
              aria-label="搜索文章"
              data-testid="search-input"
              @input="onSearchInput"
              @keydown.esc.prevent="clearSearch"
            />
            <button
              v-if="searchInput"
              type="button"
              class="absolute right-1.5 grid size-5 place-items-center rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
              aria-label="清空搜索"
              data-testid="clear-search"
              @click="clearSearch"
            >
              <CloseOutlined class="text-[10px]" />
            </button>
          </div>
          <p v-if="feeds.searchQuery" class="mt-1.5 text-[11px] text-[var(--text-muted)]">
            在标题、摘要与作者中查找「{{ feeds.searchQuery }}」，共 {{ feeds.articles.length }} 篇
          </p>
        </div>
      </header>

      <p v-if="feeds.error" class="px-4 py-2 text-xs text-rose-500 bg-rose-500/10">
        {{ feeds.error }}
      </p>

      <!-- 虚拟滚动文章列表 -->
      <ArticleList
        :articles="filteredArticles"
        :loading="feeds.loading"
        :loading-more="feeds.loadingMore"
        @open="open"
        @load-more="feeds.loadMore()"
      />

      <!-- 列表列拖拽手柄：双击复位到 400px，拖拽时给正文列留 420px -->
      <PaneSplitter v-if="!ui.isMobile" side="list" position="right" />
    </section>

    <!-- 沉浸式正文列 (带移动端平滑滑入过渡动效) -->
    <Transition name="reader-slide">
      <section v-if="showReader" class="flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--bg-surface)]">
        <template v-if="openArticle">
          <!-- 移动端顶部后退栏 -->
          <header v-if="ui.isMobile" class="flex h-14 shrink-0 items-center gap-2.5 border-b border-[var(--border-subtle)] px-3 glass-header">
            <button
              class="flex size-9 items-center justify-center rounded-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-raised)] active:scale-95 spring-transition cursor-pointer"
              aria-label="返回列表"
              data-testid="reader-back"
              @click="back"
            >
              <ArrowLeftOutlined class="text-base" />
            </button>
            <div class="min-w-0 flex-1">
              <p class="truncate text-xs font-semibold text-[var(--text-primary)]">
                {{ openArticle.feed_title }}
              </p>
            </div>
          </header>

          <!-- 顶部亚克力操作工具栏 -->
          <ArticleToolbar
            :article="openArticle"
            :content="content"
            :fetching-full-content="fetchingFullContent"
            :has-previous="hasPrevious"
            :has-next="hasNext"
            @fetch-full-content="() => handleFetchFullContent(false)"
            @previous="goPrevious"
            @next="goNext"
            @hide="() => openArticle && hideArticle(openArticle)"
          />

          <!-- 滚动正文内容 -->
          <div
            ref="readerScroll"
            class="min-h-0 flex-1 overflow-y-auto"
            data-testid="reader-scroll"
            @scroll.passive="captureProgress"
          >
            <ArticleReader
              :article="openArticle"
              :content="content"
              :loading="contentLoading"
              :fetching-full-content="fetchingFullContent"
              @fetch-full-content="() => handleFetchFullContent(false)"
              @repair-images="handleRepairImages"
            />
          </div>
        </template>

        <!-- 未打开文章时的灵动现代工作台占位 (原创手绘罗盘艺术) -->
        <div v-else class="relative flex flex-1 flex-col items-center justify-center p-6 md:p-12 overflow-y-auto select-none">
          <!-- 弥散柔和微光 -->
          <div class="pointer-events-none absolute -top-20 left-1/2 -translate-x-1/2 w-96 h-96 bg-[var(--primary-color)]/5 blur-3xl rounded-full" />

          <!-- 原创手绘阅读罗盘艺术徽标 -->
          <div class="mb-5 flex items-center justify-center">
            <ReadingCompassArt :size="130" />
          </div>

          <!-- 标题与副标题 -->
          <h2 class="text-2xl md:text-3xl font-extrabold tracking-tight text-[var(--text-primary)] text-center" style="font-family: var(--font-display)">
            探索深度阅读与智能洞察
          </h2>
          <p class="text-sm md:text-base text-[var(--text-muted)] mt-2 max-w-lg text-center leading-relaxed">
            高效聚合你的知识源流。从左侧列表选择任意文章阅读，或通过 AI 伴读助手提炼洞见。
          </p>

          <!-- 3 张现代引导卡片 -->
          <div class="w-full max-w-2xl grid grid-cols-1 md:grid-cols-3 gap-3.5 mt-8 z-10">
            <!-- 卡片 1: 今日未读 -->
            <button
              type="button"
              class="group flex flex-col items-start p-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] hover:border-[var(--primary-color)]/50 hover:bg-[color-mix(in_srgb,var(--primary-color)_3%,var(--bg-surface-raised))] shadow-xs hover:shadow-md spring-transition text-left cursor-pointer"
              data-testid="welcome-card-unread"
              @click="switchFilter('unread')"
            >
              <div class="size-9 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-base mb-3 group-hover:scale-105 spring-transition">
                <ReadOutlined />
              </div>
              <h3 class="text-sm font-bold text-[var(--text-primary)] group-hover:text-[var(--primary-color)] transition-colors">
                今日未读速览
              </h3>
              <p class="text-xs text-[var(--text-muted)] mt-1 leading-relaxed">
                快速浏览最新更新，掌握精选摘要
              </p>
            </button>

            <!-- 卡片 2: AI 伴读 -->
            <button
              type="button"
              class="group flex flex-col items-start p-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] hover:border-[var(--primary-color)]/50 hover:bg-[color-mix(in_srgb,var(--primary-color)_3%,var(--bg-surface-raised))] shadow-xs hover:shadow-md spring-transition text-left cursor-pointer"
              data-testid="welcome-card-assistant"
              @click="toggleAssistant"
            >
              <div class="size-9 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-base mb-3 group-hover:scale-105 spring-transition">
                <ThunderboltOutlined />
              </div>
              <h3 class="text-sm font-bold text-[var(--text-primary)] group-hover:text-[var(--primary-color)] transition-colors">
                AI 智能伴读
              </h3>
              <p class="text-xs text-[var(--text-muted)] mt-1 leading-relaxed">
                长文一键总结、双语翻译与交互问答
              </p>
            </button>

            <!-- 卡片 3: 订阅管理 -->
            <button
              type="button"
              class="group flex flex-col items-start p-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] hover:border-[var(--primary-color)]/50 hover:bg-[color-mix(in_srgb,var(--primary-color)_3%,var(--bg-surface-raised))] shadow-xs hover:shadow-md spring-transition text-left cursor-pointer"
              data-testid="welcome-card-subscriptions"
              @click="router.push('/subscriptions')"
            >
              <div class="size-9 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-base mb-3 group-hover:scale-105 spring-transition">
                <BookOutlined />
              </div>
              <h3 class="text-sm font-bold text-[var(--text-primary)] group-hover:text-[var(--primary-color)] transition-colors">
                订阅源与分类
              </h3>
              <p class="text-xs text-[var(--text-muted)] mt-1 leading-relaxed">
                探索优质公共源，导入与定制分组
              </p>
            </button>
          </div>

          <!-- 底部提示胶囊 (Floating Prompt Bar) -->
          <div class="mt-8 flex flex-wrap items-center justify-center gap-x-3 gap-y-1.5 px-4 py-2 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs text-xs text-[var(--text-muted)]">
            <span class="size-2 rounded-full bg-emerald-500 animate-pulse" />
            <span>快捷键：<kbd class="px-1.5 py-0.5 text-[10px] font-mono rounded bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">Ctrl + J</kbd> 唤起 AI 伴读</span>
            <span class="text-[var(--border-subtle)]">·</span>
            <span><kbd class="px-1.5 py-0.5 text-[10px] font-mono rounded bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">J</kbd> / <kbd class="px-1.5 py-0.5 text-[10px] font-mono rounded bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">K</kbd> 翻篇，<kbd class="px-1.5 py-0.5 text-[10px] font-mono rounded bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">S</kbd> 收藏，<kbd class="px-1.5 py-0.5 text-[10px] font-mono rounded bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">H</kbd> 隐藏</span>
          </div>
        </div>
      </section>
    </Transition>
  </div>
</template>
