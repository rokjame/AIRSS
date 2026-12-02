<script setup lang="ts">
/**
 * 智能信息聚合主页 (HomeView)。
 * 核心特性：
 * 1. 日期分割时间轴（今天、昨天、前天…各日期独立清晰分段）；
 * 2. 每日专属 AI 智能速览简报 (Executive Daily Briefing)；
 * 3. 每日信息按领域分类展示（技术/AI、科技/效率、科普/健康、文化读书…）；
 * 4. 结构化要点提炼呈现，彻底告别原封不动的数据流水账。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'

import { api, type Article, type EventGroup } from '@/api'
import { useFeedStore } from '@/stores/feed'
import { useAssistantStore } from '@/stores/assistant'
import HomeHeader, { type TimeRange } from './home/HomeHeader.vue'
import HomeDateSection, { type CategoryGroupData } from './home/HomeDateSection.vue'
import ReadingCompassArt from '@/components/illustrations/ReadingCompassArt.vue'

const router = useRouter()
const feeds = useFeedStore()
const assistant = useAssistantStore()

const activeRange = ref<TimeRange>('3d')
const loading = ref(false)
const rawEvents = ref<EventGroup[]>([])
const rawArticles = ref<Article[]>([])

// 存储各日期的 AI 深度摘要生成结果与生成状态
const dailyAiSummaries = ref<Record<string, string>>({})
const generatingDates = ref<Record<string, boolean>>({})

function startOfLocalDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}

function getCutoffTime(range: TimeRange): number {
  const now = new Date()
  const todayStart = startOfLocalDay(now).getTime()
  switch (range) {
    case '24h':
      return now.getTime() - 24 * 3600 * 1000
    case '3d':
      return todayStart - 2 * 24 * 3600 * 1000
    case '7d':
      return todayStart - 6 * 24 * 3600 * 1000
    case 'all':
      return 0
  }
}

interface DayWindow {
  since?: string
  until?: string
  limit: number
}

function buildDayWindows(range: TimeRange): DayWindow[] {
  const now = new Date()
  if (range === '24h') {
    return [{ since: new Date(now.getTime() - 24 * 3600 * 1000).toISOString(), limit: 100 }]
  }

  const days = range === '3d' ? 3 : range === '7d' ? 7 : 14
  const perDayLimit = range === '3d' ? 60 : range === '7d' ? 40 : 25
  const todayStart = startOfLocalDay(now).getTime()
  const dayMs = 24 * 3600 * 1000
  const windows: DayWindow[] = []

  for (let offset = 0; offset < days; offset += 1) {
    const startMs = todayStart - offset * dayMs
    const window: DayWindow = {
      since: new Date(startMs).toISOString(),
      limit: perDayLimit,
    }
    if (offset > 0) {
      window.until = new Date(startMs + dayMs).toISOString()
    }
    windows.push(window)
  }

  if (range === 'all') {
    const oldestStartMs = todayStart - (days - 1) * dayMs
    windows.push({ until: new Date(oldestStartMs).toISOString(), limit: 60 })
  }

  return windows
}

// 格式化日期 key (YYYY-MM-DD)
function toLocalDateKey(isoStr: string): string {
  try {
    const d = new Date(isoStr)
    const y = d.getFullYear()
    const m = String(d.getMonth() + 1).padStart(2, '0')
    const day = String(d.getDate()).padStart(2, '0')
    return `${y}-${m}-${day}`
  } catch {
    return '1970-01-01'
  }
}

// 格式化可读日期标题
function toLocalDateLabel(dateKey: string): { label: string; isToday: boolean } {
  try {
    const now = new Date()
    const todayKey = toLocalDateKey(now.toISOString())
    const yesterday = new Date(now.getTime() - 24 * 3600 * 1000)
    const yesterdayKey = toLocalDateKey(yesterday.toISOString())

    const [yStr, mStr, dStr] = dateKey.split('-')
    const year = Number(yStr)
    const month = Number(mStr)
    const day = Number(dStr)
    const d = new Date(year, month - 1, day)
    const weekdays = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六']
    const weekday = weekdays[d.getDay()] || ''

    if (dateKey === todayKey) {
      return { label: `${month}月${day}日 · 今天 (${weekday})`, isToday: true }
    }
    if (dateKey === yesterdayKey) {
      return { label: `${month}月${day}日 · 昨天 (${weekday})`, isToday: false }
    }
    return { label: `${month}月${day}日 · ${weekday}`, isToday: false }
  } catch {
    return { label: dateKey, isToday: false }
  }
}

// 获取特定订阅源的所属分类
function getCategoryName(feedId: number): string {
  const list = feeds.subscriptions || []
  const sub = list.find((s) => s.feed_id === feedId)
  if (!sub || !sub.category || !sub.category.trim()) {
    return '综合资讯'
  }
  return sub.category.trim()
}

// 核心计算属性：构建「日期分割 -> 分类展示」的层次结构数据
const dateSections = computed(() => {
  const cutoff = getCutoffTime(activeRange.value)

  // 1. 过滤时间范围
  const filteredEvents = rawEvents.value.filter((grp) => {
    if (cutoff === 0) return true
    return grp.articles.some((art) => {
      try {
        return new Date(art.published_at).getTime() >= cutoff
      } catch {
        return true
      }
    })
  })

  // 收集事件文章 ID 避免单文重复
  const clusteredIds = new Set<number>()
  for (const grp of filteredEvents) {
    for (const a of grp.articles) {
      clusteredIds.add(a.article_id)
    }
  }

  const filteredArticles = rawArticles.value.filter((art) => {
    if (clusteredIds.has(art.id)) return false
    if (cutoff === 0) return true
    try {
      return new Date(art.published_at).getTime() >= cutoff
    } catch {
      return true
    }
  })

  // 2. 按日期聚合 (Date -> { articles, events })
  const dateMap = new Map<string, { articles: Article[]; events: EventGroup[] }>()

  // 归并文章到日期
  for (const art of filteredArticles) {
    const key = toLocalDateKey(art.published_at)
    if (!dateMap.has(key)) dateMap.set(key, { articles: [], events: [] })
    dateMap.get(key)!.articles.push(art)
  }

  // 归并事件到日期
  for (const ev of filteredEvents) {
    const mainArt = ev.articles[0]
    if (!mainArt) continue
    const key = toLocalDateKey(mainArt.published_at)
    if (!dateMap.has(key)) dateMap.set(key, { articles: [], events: [] })
    dateMap.get(key)!.events.push(ev)
  }

  // 3. 将日期降序排列并构建分类专栏
  const sortedDates = Array.from(dateMap.keys()).sort().reverse()

  return sortedDates.map((dateKey) => {
    const data = dateMap.get(dateKey)!
    const { label, isToday } = toLocalDateLabel(dateKey)

    // 在该日期下按分类归组
    const catMap = new Map<string, { articles: Article[]; events: EventGroup[] }>()

    for (const art of data.articles) {
      const cat = getCategoryName(art.feed_id)
      if (!catMap.has(cat)) catMap.set(cat, { articles: [], events: [] })
      catMap.get(cat)!.articles.push(art)
    }

    for (const ev of data.events) {
      const mainArt = ev.articles[0]
      const cat = mainArt ? getCategoryName(mainArt.feed_id) : '综合资讯'
      if (!catMap.has(cat)) catMap.set(cat, { articles: [], events: [] })
      catMap.get(cat)!.events.push(ev)
    }

    // 分类按内容数量降序排列
    const categoryGroups: CategoryGroupData[] = Array.from(catMap.entries())
      .map(([name, catData]) => ({
        name,
        articles: catData.articles,
        events: catData.events,
      }))
      .sort((a, b) => (b.articles.length + b.events.length) - (a.articles.length + a.events.length))

    return {
      dateKey,
      dateLabel: label,
      isToday,
      articles: data.articles,
      events: data.events,
      categoryGroups,
    }
  })
})

const totalEventCount = computed(() => {
  return dateSections.value.reduce((acc, d) => acc + d.events.length, 0)
})

const totalArticleCount = computed(() => {
  return dateSections.value.reduce((acc, d) => acc + d.articles.length, 0)
})

let loadToken = 0

async function loadData(): Promise<void> {
  const token = ++loadToken
  loading.value = true
  const windows = buildDayWindows(activeRange.value)
  try {
    const [eventsRes, , ...articlePages] = await Promise.all([
      api.events().catch(() => null),
      feeds.loadSubscriptions().catch(() => null),
      ...windows.map((win) =>
        api
          .articles({
            filter: 'all',
            limit: win.limit,
            since: win.since,
            until: win.until,
          })
          .catch(() => null),
      ),
    ])
    if (token !== loadToken) return

    if (eventsRes?.groups) {
      rawEvents.value = eventsRes.groups
    }

    const merged = new Map<number, Article>()
    for (const page of articlePages) {
      if (!page?.articles) continue
      for (const art of page.articles) {
        if (!merged.has(art.id)) merged.set(art.id, art)
      }
    }
    rawArticles.value = Array.from(merged.values()).sort(
      (a, b) => new Date(b.published_at).getTime() - new Date(a.published_at).getTime(),
    )
  } finally {
    if (token === loadToken) loading.value = false
  }
}

watch(activeRange, () => {
  void loadData()
})

async function handleGenerateSummary(dateKey: string): Promise<void> {
  const section = dateSections.value.find((s) => s.dateKey === dateKey)
  if (!section || section.articles.length === 0) {
    message.info('该日期暂无可提炼的文章')
    return
  }

  if (!assistant.enabled) {
    message.info('当前未接入 AI 网关，已为你呈现本地智能规则提炼要点')
    return
  }

  generatingDates.value[dateKey] = true
  try {
    const articleIds = section.articles.map((a) => a.id).slice(0, 30)
    const job = await api.batch({ article_ids: articleIds, limit: articleIds.length })

    // 轮询 Job 结果
    const timer = setInterval(async () => {
      try {
        const polled = await api.job(job.id)
        if (polled.status === 'success' || polled.status === 'completed') {
          clearInterval(timer)
          generatingDates.value[dateKey] = false
          if (polled.result) {
            dailyAiSummaries.value[dateKey] = String(polled.result)
            message.success(`${section.dateLabel} AI 简报已生成`)
          }
        } else if (polled.status === 'failed') {
          clearInterval(timer)
          generatingDates.value[dateKey] = false
          message.error(polled.error || 'AI 简报生成失败')
        }
      } catch {
        clearInterval(timer)
        generatingDates.value[dateKey] = false
      }
    }, 2000)
  } catch (exc) {
    generatingDates.value[dateKey] = false
    message.error('启动 AI 简报失败')
  }
}

function handleSelectArticle(articleId: number): void {
  feeds.openArticleId = articleId
  router.push(`/a/${articleId}`)
}

async function loadRecentJobs(): Promise<void> {
  try {
    const list = await api.jobs()
    for (const job of list) {
      if (job.kind === 'batch' && (job.status === 'success' || job.status === 'completed') && job.result) {
        const dateKey = toLocalDateKey(job.created_at)
        if (!dailyAiSummaries.value[dateKey]) {
          dailyAiSummaries.value[dateKey] = String(job.result)
        }
      }
    }
  } catch {
    // ignore
  }
}

onMounted(() => {
  if (!assistant.status.target_language) {
    void assistant.loadStatus()
  }
  void loadData()
  void loadRecentJobs()
})
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)] overflow-hidden" data-testid="home-view">
    <!-- 顶部控制台 -->
    <HomeHeader
      :active-range="activeRange"
      :event-count="totalEventCount"
      :article-count="totalArticleCount"
      :loading="loading"
      @update:active-range="activeRange = $event"
      @refresh="loadData"
    />

    <!-- 内容主视区：独立内部滚动，顶栏永不出现滚动条 -->
    <main class="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6 [scrollbar-gutter:stable]">
      <div class="max-w-7xl w-full mx-auto">
      <!-- 加载中骨架屏 -->
      <div
        v-if="loading && rawArticles.length === 0 && rawEvents.length === 0"
        class="space-y-6"
        data-testid="home-loading"
      >
        <div class="h-44 rounded-3xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]/60 animate-pulse p-6" />
        <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          <div
            v-for="i in 6"
            :key="i"
            class="h-48 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]/50 animate-pulse p-5"
          />
        </div>
      </div>

      <!-- 空状态 -->
      <div
        v-else-if="dateSections.length === 0"
        class="py-16 text-center"
        data-testid="home-empty"
      >
        <div class="mx-auto mb-4 flex justify-center">
          <ReadingCompassArt :size="120" />
        </div>
        <h3 class="text-base font-bold text-[var(--text-primary)]">所选时间段暂无简报内容</h3>
        <p class="text-xs text-[var(--text-muted)] mt-1 max-w-sm mx-auto">
          可以尝试在顶栏选择“全部时间”，或进入三栏阅读模式添加与同步更多订阅源。
        </p>
      </div>

      <!-- 按日期分割的主体简报流 (Date-Partitioned Briefing Sections) -->
      <div v-else class="space-y-12">
        <HomeDateSection
          v-for="section in dateSections"
          :key="section.dateKey"
          :date-key="section.dateKey"
          :date-label="section.dateLabel"
          :is-today="section.isToday"
          :articles="section.articles"
          :events="section.events"
          :category-groups="section.categoryGroups"
          :ai-summary-text="dailyAiSummaries[section.dateKey]"
          :is-generating="generatingDates[section.dateKey]"
          :assistant-enabled="assistant.enabled"
          @select-article="handleSelectArticle"
          @generate-summary="handleGenerateSummary"
        />
      </div>
      </div>
    </main>
  </div>
</template>
