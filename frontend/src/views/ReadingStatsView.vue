<script setup lang="ts">
/**
 * 阅读统计与阅读报告。
 *
 * 统计图全部用 CSS 柱状条画，不引入图表库：这里只有"每天读了几篇"一种数据形状，
 * 一个库几十 KB 只为画 7 根柱子不划算，而且图表库的默认配色会盖掉设计系统的强调色。
 *
 * 块的顺序是固定的：先给这一期的总量（读了多久、读了几篇），再给分布（哪天读的、
 * 读的哪个源、什么时间读的），最后才是需要 AI 的阅读报告。先看事实，再看解读。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  BarChartOutlined,
  ClockCircleOutlined,
  FileTextOutlined,
  FireOutlined,
  LeftOutlined,
  LinkOutlined,
  ReadOutlined,
  ReloadOutlined,
  RightOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import { Button as AButton, message } from 'ant-design-vue'

import PageHeader from '@/components/PageHeader.vue'
import {
  api,
  ApiError,
  type Job,
  type ReadingReport,
  type ReadingStats,
} from '@/api'

type PeriodKey = 'week' | 'month' | 'year' | 'all'

const PERIOD_TABS: { value: PeriodKey; label: string }[] = [
  { value: 'week', label: '按周' },
  { value: 'month', label: '按月' },
  { value: 'year', label: '按年' },
  { value: 'all', label: '全部' },
]

const tzMinutes = -new Date().getTimezoneOffset()

const period = ref<PeriodKey>('week')
const offset = ref(0)
const stats = ref<ReadingStats | null>(null)
const loading = ref(false)
const error = ref('')

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    stats.value = await api.readingStats({
      period: period.value,
      offset: offset.value,
      tz_minutes: tzMinutes,
    })
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '统计加载失败'
  } finally {
    loading.value = false
  }
}

function switchPeriod(next: PeriodKey): void {
  if (period.value === next) return
  period.value = next
  offset.value = 0
  void load()
}

function goPrevious(): void {
  offset.value += 1
  void load()
}

function goNext(): void {
  if (offset.value <= 0) return
  offset.value -= 1
  void load()
}

// ---------- 柱状分布 ----------

interface Bar {
  label: string
  reads: number
  title: string
}

/**
 * 后端只返回有阅读记录的桶，图上却需要连续的日期：
 * 空白的那几天必须画成 0，否则"周三读了 5 篇、周四没读"会连成一根斜坡。
 * 补齐的边界按用户时区推算，与后端 strftime 的 modifier 同一套口径。
 */
const bars = computed<Bar[]>(() => {
  const data = stats.value
  if (data == null) return []
  const counts = new Map(data.series.map((item) => [item.bucket, item.reads]))
  const pick = (key: string, label: string): Bar => ({
    label,
    reads: counts.get(key) ?? 0,
    title: `${key} · ${counts.get(key) ?? 0} 次`,
  })

  if (data.period === 'all' || data.start == null) {
    return data.series.map((item) => pick(item.bucket, item.bucket.slice(2)))
  }

  const startMs = new Date(data.start).getTime() + data.tz_minutes * 60_000
  const endMs = new Date(data.end).getTime() + data.tz_minutes * 60_000 - 1
  const out: Bar[] = []

  if (data.period === 'year') {
    const first = new Date(startMs)
    const last = new Date(endMs)
    let year = first.getUTCFullYear()
    let month = first.getUTCMonth()
    while (
      year < last.getUTCFullYear() ||
      (year === last.getUTCFullYear() && month <= last.getUTCMonth())
    ) {
      const key = `${year}-${String(month + 1).padStart(2, '0')}`
      out.push(pick(key, `${month + 1}月`))
      month += 1
      if (month === 12) {
        month = 0
        year += 1
      }
    }
    return out
  }

  for (let cursor = startMs; cursor <= endMs; cursor += 86_400_000) {
    const day = new Date(cursor)
    const key = `${day.getUTCFullYear()}-${String(day.getUTCMonth() + 1).padStart(2, '0')}-${String(
      day.getUTCDate(),
    ).padStart(2, '0')}`
    out.push(pick(key, `${day.getUTCMonth() + 1}/${day.getUTCDate()}`))
  }
  return out
})

const peak = computed(() => Math.max(1, ...bars.value.map((bar) => bar.reads)))
const hasReads = computed(() => (stats.value?.reads ?? 0) > 0)

function barHeight(reads: number): string {
  // 最小 2px：有读数但远低于峰值的那天也要看得见，不能塌成一条线。
  if (reads <= 0) return '2px'
  return `${Math.max(3, Math.round((reads / peak.value) * 100))}%`
}

const periodLabel = computed(() => stats.value?.label ?? '')

const feedPeak = computed(() =>
  Math.max(1, ...(stats.value?.by_feed ?? []).map((item) => item.reads)),
)
const hourPeak = computed(() => Math.max(1, ...(stats.value?.by_hour ?? [0])))

// ---------- 阅读报告 ----------

const reportJob = ref<Job | null>(null)
const starting = ref(false)
let timer: number | null = null

const reportRunning = computed(
  () =>
    reportJob.value != null &&
    (reportJob.value.status === 'pending' || reportJob.value.status === 'running'),
)

const report = computed<ReadingReport | null>(() => {
  const raw = reportJob.value?.result
  if (typeof raw !== 'string' || raw === '') return null
  try {
    return JSON.parse(raw) as ReadingReport
  } catch {
    return null
  }
})

const sourceById = computed(() => {
  const map = new Map<number, ReadingReport['sources'][number]>()
  for (const source of report.value?.sources ?? []) map.set(source.id, source)
  return map
})

function stopWatching(): void {
  if (timer != null) {
    window.clearInterval(timer)
    timer = null
  }
}

function watchJob(): void {
  stopWatching()
  timer = window.setInterval(async () => {
    if (reportJob.value == null) return
    try {
      reportJob.value = await api.job(reportJob.value.id)
    } catch {
      stopWatching()
      return
    }
    if (!reportRunning.value) stopWatching()
  }, 1500)
}

async function generateReport(): Promise<void> {
  if (starting.value || reportRunning.value) return
  starting.value = true
  try {
    reportJob.value = await api.readingReport({
      period: period.value,
      offset: offset.value,
      tz_minutes: tzMinutes,
    })
    watchJob()
    message.success('已开始生成本期阅读报告')
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '生成失败')
  } finally {
    starting.value = false
  }
}

function sourceLabel(id: number): string {
  return sourceById.value.get(id)?.title ?? `文章 ${id}`
}

function sourceKindNote(kind: string): string {
  if (kind === 'rss_excerpt') return '仅摘要'
  if (kind === 'missing') return '无正文'
  return ''
}

onMounted(() => void load())
onBeforeUnmount(stopWatching)
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <PageHeader
      title="阅读统计"
      subtitle="读完的每一篇都记在这里，翻页可以回看更早的周期"
      :icon="BarChartOutlined"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="load">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
      </template>
    </PageHeader>

    <main class="flex-1 min-w-0 h-full overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable]">
      <div class="mx-auto max-w-4xl space-y-6">
        <!-- 周期切换与翻页 -->
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div
            class="inline-flex items-center gap-0.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-0.5"
            data-testid="reading-period-tabs"
          >
            <button
              v-for="tab in PERIOD_TABS"
              :key="tab.value"
              type="button"
              class="rounded-lg px-3 py-1.5 text-xs font-medium spring-transition cursor-pointer"
              :class="
                period === tab.value
                  ? 'bg-[var(--primary-color)] text-white shadow-xs'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)]'
              "
              @click="switchPeriod(tab.value)"
            >
              {{ tab.label }}
            </button>
          </div>

          <div class="flex items-center gap-2">
            <button
              type="button"
              class="flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] spring-transition cursor-pointer hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 disabled:opacity-40 disabled:cursor-default"
              aria-label="上一期"
              :disabled="!stats?.can_navigate"
              @click="goPrevious"
            >
              <LeftOutlined class="text-[10px]" />
            </button>
            <span class="min-w-40 text-center text-xs font-medium text-[var(--text-primary)]">
              {{ periodLabel }}
            </span>
            <button
              type="button"
              class="flex size-7 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] spring-transition cursor-pointer hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 disabled:opacity-40 disabled:cursor-default"
              aria-label="下一期"
              :disabled="!stats?.has_next"
              @click="goNext"
            >
              <RightOutlined class="text-[10px]" />
            </button>
          </div>
        </div>

        <p v-if="error" class="text-xs font-medium text-rose-500">{{ error }}</p>

        <!-- 总量 -->
        <section class="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4">
            <div class="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
              <ReadOutlined /> 阅读次数
            </div>
            <div class="mt-1.5 text-2xl font-bold tabular-nums" style="font-family: var(--font-display)">
              {{ stats?.reads ?? 0 }}
            </div>
          </div>
          <div class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4">
            <div class="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
              <FileTextOutlined /> 涉及文章
            </div>
            <div class="mt-1.5 text-2xl font-bold tabular-nums" style="font-family: var(--font-display)">
              {{ stats?.articles ?? 0 }}
            </div>
          </div>
          <div class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4">
            <div class="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
              <FireOutlined /> 活跃天数
            </div>
            <div class="mt-1.5 text-2xl font-bold tabular-nums" style="font-family: var(--font-display)">
              {{ stats?.active_days ?? 0 }}
            </div>
          </div>
          <div class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4">
            <div class="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
              <ClockCircleOutlined /> 未读积压
            </div>
            <div class="mt-1.5 text-2xl font-bold tabular-nums" style="font-family: var(--font-display)">
              {{ stats?.unread_backlog ?? 0 }}
            </div>
          </div>
        </section>

        <!-- 逐日 / 逐月分布 -->
        <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-5 shadow-xs">
          <div class="mb-4 flex items-center justify-between">
            <h2 class="text-sm font-semibold">阅读分布</h2>
            <span class="text-[11px] text-[var(--text-muted)]">
              峰值 {{ peak }} 次 / {{ period === 'year' || period === 'all' ? '月' : '天' }}
            </span>
          </div>

          <div v-if="!hasReads" class="py-8 text-center text-xs text-[var(--text-muted)]">
            这一{{ period === 'all' ? '段' : '期' }}还没有阅读记录
          </div>

          <div v-else class="flex h-40 items-end gap-1 overflow-x-auto">
            <div
              v-for="bar in bars"
              :key="bar.title"
              class="group flex h-full min-w-2 flex-1 flex-col items-center justify-end gap-1"
              :title="bar.title"
            >
              <div
                class="w-full rounded-t-sm spring-transition"
                :class="
                  bar.reads > 0
                    ? 'bg-[var(--primary-color)] group-hover:opacity-80'
                    : 'bg-[var(--border-subtle)]'
                "
                :style="{ height: barHeight(bar.reads) }"
              />
              <span class="truncate text-[9px] leading-none text-[var(--text-muted)]">
                {{ bars.length > 20 ? '' : bar.label }}
              </span>
            </div>
          </div>
        </section>

        <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <!-- 按来源 -->
          <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-5 shadow-xs">
            <h2 class="mb-4 text-sm font-semibold">读得最多的来源</h2>
            <div v-if="(stats?.by_feed.length ?? 0) === 0" class="py-6 text-center text-xs text-[var(--text-muted)]">
              还没有数据
            </div>
            <div v-else class="space-y-2.5">
              <div v-for="item in stats?.by_feed ?? []" :key="item.feed_id" class="space-y-1">
                <div class="flex items-center justify-between gap-3 text-[11px]">
                  <span class="truncate text-[var(--text-secondary)]">{{ item.feed_title || '未命名订阅源' }}</span>
                  <span class="shrink-0 tabular-nums font-semibold">{{ item.reads }}</span>
                </div>
                <div class="h-1.5 overflow-hidden rounded-full bg-[var(--bg-surface-sunken)]">
                  <div
                    class="h-full rounded-full bg-[var(--primary-color)]"
                    :style="{ width: `${Math.round((item.reads / feedPeak) * 100)}%` }"
                  />
                </div>
              </div>
            </div>
          </section>

          <!-- 时段分布 -->
          <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-5 shadow-xs">
            <h2 class="mb-4 text-sm font-semibold">阅读时段</h2>
            <div class="flex h-32 items-end gap-0.5">
              <div
                v-for="(reads, hour) in stats?.by_hour ?? []"
                :key="hour"
                class="group flex h-full flex-1 flex-col items-center justify-end gap-1"
                :title="`${hour}:00 · ${reads} 次`"
              >
                <div
                  class="w-full rounded-t-sm"
                  :class="reads > 0 ? 'bg-[var(--primary-color)]' : 'bg-[var(--border-subtle)]'"
                  :style="{
                    height: reads > 0 ? `${Math.max(4, Math.round((reads / hourPeak) * 100))}%` : '2px',
                  }"
                />
              </div>
            </div>
            <div class="mt-2 flex justify-between text-[9px] text-[var(--text-muted)]">
              <span>0 点</span>
              <span>6 点</span>
              <span>12 点</span>
              <span>18 点</span>
              <span>23 点</span>
            </div>
          </section>
        </div>

        <!-- 阅读报告 -->
        <section class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-5 shadow-xs">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 class="flex items-center gap-1.5 text-sm font-semibold">
                <ThunderboltOutlined class="text-[var(--primary-color)]" />
                本期阅读报告
              </h2>
              <p class="mt-1 text-[11px] leading-relaxed text-[var(--text-muted)]">
                把这一期读过的文章交给 AI 做一次复盘：分成几个主题、建议先补读哪几篇。
                只使用本地已缓存的正文，不会替你重新抓取网页。
              </p>
            </div>
            <a-button
              type="primary"
              size="small"
              :loading="starting || reportRunning"
              :disabled="!hasReads"
              @click="generateReport"
            >
              {{ reportRunning ? '正在生成…' : '生成报告' }}
            </a-button>
          </div>

          <p v-if="reportJob?.error" class="mt-3 text-xs font-medium text-rose-500">
            {{ reportJob.error }}
          </p>

          <div
            v-if="reportRunning"
            class="mt-3 h-1.5 overflow-hidden rounded-full bg-[var(--bg-surface-sunken)]"
          >
            <div
              class="h-full rounded-full bg-[var(--primary-color)] transition-all duration-300"
              :style="{
                width: `${
                  reportJob && reportJob.total > 0
                    ? Math.min(100, Math.round((reportJob.progress / reportJob.total) * 100))
                    : 8
                }%`,
              }"
            />
          </div>

          <div v-if="report" class="mt-4 space-y-5" data-testid="reading-report">
            <p class="whitespace-pre-wrap text-xs leading-relaxed text-[var(--text-primary)]">
              {{ report.overview }}
            </p>

            <div class="space-y-3">
              <div
                v-for="topic in report.topics"
                :key="topic.title"
                class="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] p-3.5"
              >
                <div class="text-xs font-bold text-[var(--text-primary)]">{{ topic.title }}</div>
                <p class="mt-1.5 whitespace-pre-wrap text-[11px] leading-relaxed text-[var(--text-secondary)]">
                  {{ topic.summary }}
                </p>
                <div class="mt-2 flex flex-wrap gap-1.5">
                  <a
                    v-for="id in topic.source_ids"
                    :key="id"
                    :href="`/a/${sourceById.get(id)?.article_id ?? id}`"
                    class="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 spring-transition"
                  >
                    <LinkOutlined class="text-[9px]" />
                    <span class="max-w-56 truncate">{{ sourceLabel(id) }}</span>
                    <span v-if="sourceKindNote(sourceById.get(id)?.kind ?? '')" class="text-[var(--text-muted)]">
                      · {{ sourceKindNote(sourceById.get(id)?.kind ?? '') }}
                    </span>
                  </a>
                </div>
              </div>
            </div>

            <div v-if="report.reading_order.length > 0">
              <h3 class="mb-2 text-xs font-semibold">建议补读顺序</h3>
              <ol class="space-y-1.5">
                <li
                  v-for="(item, index) in report.reading_order"
                  :key="item.source_id"
                  class="flex gap-2 text-[11px] leading-relaxed text-[var(--text-secondary)]"
                >
                  <span class="shrink-0 font-semibold text-[var(--primary-color)]">{{ index + 1 }}.</span>
                  <span>
                    <a
                      :href="`/a/${sourceById.get(item.source_id)?.article_id ?? item.source_id}`"
                      class="font-medium text-[var(--text-primary)] hover:text-[var(--primary-color)]"
                    >
                      {{ sourceLabel(item.source_id) }}
                    </a>
                    ——{{ item.reason }}
                  </span>
                </li>
              </ol>
            </div>

            <div v-if="report.caveats.length > 0">
              <h3 class="mb-1.5 text-xs font-semibold">需要留意</h3>
              <ul class="space-y-1">
                <li
                  v-for="caveat in report.caveats"
                  :key="caveat"
                  class="text-[11px] leading-relaxed text-[var(--text-muted)]"
                >
                  · {{ caveat }}
                </li>
              </ul>
            </div>
          </div>
        </section>
      </div>
    </main>
  </div>
</template>
