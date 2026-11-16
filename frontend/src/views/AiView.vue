<script setup lang="ts">
/**
 * AI 页：批量总结、知识库、事件聚合。
 *
 * 三块共用一个页面而不是三个路由——它们都属于"离线整理"，
 * 用户切换时不该丢掉正在跑的批量任务进度。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  RobotOutlined,
  SettingOutlined,
  FileTextOutlined,
  BookOutlined,
  SearchOutlined,
  FolderOutlined,
  ThunderboltOutlined,
  CheckCircleOutlined,
  LoadingOutlined,
  CopyOutlined,
} from '@ant-design/icons-vue'
import { Select as ASelect, message } from 'ant-design-vue'

import PageHeader from '@/components/PageHeader.vue'
import {
  api,
  ApiError,
  type EventGroup,
  type Job,
  type KbChunk,
  type KbDocument,
  type KbHit,
} from '@/api'
import { useAssistantStore } from '@/stores/assistant'
import { useFeedStore } from '@/stores/feed'

const router = useRouter()
const assistant = useAssistantStore()
const feeds = useFeedStore()

const tab = ref<'batch' | 'kb' | 'events'>('batch')
const error = ref('')

// ---------- 批量总结 ----------

const batchFilter = ref<'unread' | 'all' | 'favorite'>('unread')
const batchLimit = ref(50)
const batchFilterOptions = [
  { value: 'unread', label: '仅未读' },
  { value: 'all', label: '全部' },
  { value: 'favorite', label: '仅收藏' },
]
const batchLimitOptions = [
  { value: 20, label: '20 篇' },
  { value: 50, label: '50 篇' },
  { value: 100, label: '100 篇' },
]
const job = ref<Job | null>(null)
const starting = ref(false)
let jobTimer: number | null = null

function copyResult(text: unknown): void {
  const content = typeof text === 'string' ? text : JSON.stringify(text ?? '', null, 2)
  navigator.clipboard.writeText(content)
  message.success('已复制到剪贴板')
}

const jobRunning = computed(() => job.value != null && (job.value.status === 'pending' || job.value.status === 'running'))
const progressPercent = computed(() => {
  if (!job.value || job.value.total <= 0) return 0
  return Math.min(100, Math.round((job.value.progress / job.value.total) * 100))
})

async function startBatch(): Promise<void> {
  if (starting.value) return
  starting.value = true
  error.value = ''
  try {
    const payload: Parameters<typeof api.batch>[0] = {
      scope: feeds.scope,
      filter: batchFilter.value,
      limit: batchLimit.value,
    }
    if (feeds.feedId != null) payload.feed_id = feeds.feedId
    if (feeds.category) payload.category = feeds.category
    job.value = await api.batch(payload)
    watchJob()
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '启动失败'
  } finally {
    starting.value = false
  }
}

function watchJob(): void {
  stopWatching()
  jobTimer = window.setInterval(async () => {
    if (!job.value) return
    try {
      job.value = await api.job(job.value.id)
    } catch {
      stopWatching()
      return
    }
    if (!jobRunning.value) stopWatching()
  }, 1500)
}

function stopWatching(): void {
  if (jobTimer != null) {
    window.clearInterval(jobTimer)
    jobTimer = null
  }
}

// ---------- 知识库 ----------

const documents = ref<KbDocument[]>([])
const kbEnabled = ref(true)
const kbReason = ref('')
const capacity = ref(0)
const kbTotal = ref(0)
const chunks = ref(0)
const kbLoading = ref(false)
const uploadInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const query = ref('')
const hits = ref<KbHit[]>([])
const searching = ref(false)
const selected = ref<KbDocument | null>(null)
const docChunks = ref<KbChunk[]>([])

async function loadKb(): Promise<void> {
  kbLoading.value = true
  try {
    const result = await api.kbDocuments()
    kbEnabled.value = result.enabled
    kbReason.value = result.reason
    documents.value = result.documents
    capacity.value = result.capacity
    kbTotal.value = result.total
    chunks.value = result.chunks
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '知识库加载失败'
  } finally {
    kbLoading.value = false
  }
}

async function upload(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  uploading.value = true
  error.value = ''
  try {
    const result = await api.kbUpload(file)
    if (result.embed_reason) error.value = result.embed_reason
    await loadKb()
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '上传失败'
  } finally {
    uploading.value = false
    if (uploadInput.value) uploadInput.value.value = ''
  }
}

async function removeDocument(doc: KbDocument): Promise<void> {
  if (!window.confirm(`删除「${doc.title}」？删除后它的内容不再可检索。`)) return
  try {
    await api.kbDelete(doc.id)
    if (selected.value?.id === doc.id) selected.value = null
    await loadKb()
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '删除失败'
  }
}

async function openDocument(doc: KbDocument): Promise<void> {
  selected.value = doc
  docChunks.value = []
  try {
    docChunks.value = await api.kbChunks(doc.id)
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '读取片段失败'
  }
}

/** 助手面板里点了知识库引用：切到知识库页并展开那份文档，滚到引用片段 */
watch(
  () => assistant.kbFocus,
  async (focus) => {
    if (!focus) return
    tab.value = 'kb'
    const doc = documents.value.find((item) => item.id === focus.documentId)
    if (!doc) {
      await loadKb()
    }
    const target = documents.value.find((item) => item.id === focus.documentId)
    if (!target) return
    if (selected.value?.id !== target.id) await openDocument(target)
    await nextTick()
    document
      .querySelector(`[data-chunk-seq="${focus.seq}"]`)
      ?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  },
)

async function search(): Promise<void> {
  const q = query.value.trim()
  if (!q || searching.value) return
  searching.value = true
  try {
    const result = await api.kbSearch(q)
    hits.value = result.hits
    if (!result.enabled) error.value = result.reason
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '检索失败'
  } finally {
    searching.value = false
  }
}

// ---------- 事件聚合 ----------

const events = ref<EventGroup[]>([])
const eventsEnabled = ref(false)
const eventsReason = ref('')
const expanded = ref<Set<number>>(new Set())
const eventsLoading = ref(false)

async function loadEvents(): Promise<void> {
  eventsLoading.value = true
  try {
    const result = await api.events()
    eventsEnabled.value = result.enabled
    eventsReason.value = result.reason ?? ''
    events.value = result.groups
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '事件加载失败'
  } finally {
    eventsLoading.value = false
  }
}

function toggleGroup(index: number): void {
  const next = new Set(expanded.value)
  if (next.has(index)) next.delete(index)
  else next.add(index)
  expanded.value = next
}

function switchTab(next: 'batch' | 'kb' | 'events'): void {
  tab.value = next
  error.value = ''
  if (next === 'kb' && documents.value.length === 0) void loadKb()
  if (next === 'events' && events.value.length === 0) void loadEvents()
}

onMounted(async () => {
  if (assistant.status.enabled || !assistant.status.target_language) await assistant.loadStatus()
  await loadKb()
})

onBeforeUnmount(() => {
  stopWatching()
})
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <!-- 全站统一标准化标题栏 -->
    <PageHeader
      title="AI 智库工作台"
      subtitle="深度批量总结、专属知识库 RAG 与事件脉络"
      :icon="RobotOutlined"
    >
      <template #actions>
        <!-- 分段切换器：与全站数据栏/切换器完全同构的高级胶囊控制器 -->
        <div class="flex items-center gap-1 p-0.5 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
          <button
            v-for="item in [
              { key: 'batch', label: '批量总结' },
              { key: 'kb', label: '知识库' },
              { key: 'events', label: '事件脉络' },
            ]"
            :key="item.key"
            class="px-3.5 py-1.5 rounded-lg text-xs font-semibold spring-transition cursor-pointer"
            :class="
              tab === item.key
                ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs font-bold'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] font-medium'
            "
            :data-testid="`ai-tab-${item.key}`"
            @click="switchTab(item.key as 'batch' | 'kb' | 'events')"
          >
            {{ item.label }}
          </button>
        </div>

        <span class="hidden sm:inline-flex">
          <button
            type="button"
            class="flex items-center gap-1.5 h-8 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:bg-[var(--bg-surface-raised)] text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--primary-color)]/30 active:scale-95 spring-transition cursor-pointer shadow-2xs"
            @click="router.push({ path: '/settings', query: { tab: 'ai-config' } })"
          >
            <SettingOutlined class="text-xs" />
            <span>配置网关</span>
          </button>
        </span>
      </template>
    </PageHeader>

    <!-- 工作台双栏全高布局：左右结构 100% 对齐系统设置与订阅管理 -->
    <div class="min-h-0 flex-1 flex flex-col md:flex-row overflow-hidden bg-[var(--bg-surface)]">
      <!-- 左侧：AI 智库导航侧栏 (统一标准规格 aside) -->
      <aside class="w-full md:w-64 lg:w-72 shrink-0 border-b md:border-b-0 md:border-r border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]/70 backdrop-blur-md flex flex-col min-h-0 select-none">
        <!-- 统一标准侧栏头 (h-12, px-4, border-b) -->
        <div class="h-12 px-4 border-b border-[var(--border-subtle)] flex items-center justify-between shrink-0">
          <div class="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
            <RobotOutlined class="text-[var(--primary-color)] text-sm" />
            <span>智库功能导航</span>
          </div>
          <span class="text-[11px] text-[var(--text-muted)] font-medium">3 个核心功能</span>
        </div>

        <!-- 统一导航条目容器 -->
        <div class="flex-1 overflow-y-auto p-2.5 space-y-1">
          <!-- 批量总结与研报 -->
          <button
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="
              tab === 'batch'
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] border-transparent'
            "
            @click="switchTab('batch')"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <FileTextOutlined class="text-sm shrink-0" />
              <span class="truncate">批量总结与研报</span>
            </div>
            <span v-if="jobRunning" class="text-[10px] font-mono text-[var(--primary-color)] bg-[var(--primary-color)]/10 px-1.5 py-0.5 rounded-full animate-pulse">
              执行中
            </span>
          </button>

          <!-- 专属知识库 RAG -->
          <button
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="
              tab === 'kb'
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] border-transparent'
            "
            @click="switchTab('kb')"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <BookOutlined class="text-sm shrink-0" />
              <span class="truncate">专属知识库</span>
            </div>
            <span class="text-[11px] text-[var(--text-muted)] font-mono">
              {{ documents.length }} 篇
            </span>
          </button>

          <!-- 事件聚类与脉络 -->
          <button
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="
              tab === 'events'
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] border-transparent'
            "
            @click="switchTab('events')"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <ThunderboltOutlined class="text-sm shrink-0" />
              <span class="truncate">事件脉络聚合</span>
            </div>
            <span class="text-[11px] text-[var(--text-muted)] font-mono">
              {{ events.length }} 组
            </span>
          </button>

          <!-- 系统服务区块 -->
          <div class="pt-3 pb-1 px-2 text-[10px] font-semibold text-[var(--text-muted)] uppercase tracking-wider">
            模型与网关
          </div>

          <!-- 网关设置快速入口 -->
          <button
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3 border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)]"
            @click="router.push({ path: '/settings', query: { tab: 'ai-config' } })"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <SettingOutlined class="text-sm shrink-0" />
              <span class="truncate">模型与网关设置</span>
            </div>
            <span
              class="size-1.5 rounded-full"
              :class="assistant.enabled ? 'bg-[var(--primary-color)]' : 'bg-[var(--text-muted)]'"
            />
          </button>
        </div>
      </aside>

      <!-- 右侧：全高独立滚动区域，包含居中 max-w-4xl 规范卡片容器 -->
      <main class="flex-1 min-w-0 h-full overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable] bg-[var(--bg-surface)]">
        <div class="mx-auto max-w-4xl space-y-6">
          <div
            v-if="!assistant.enabled"
            class="glass-card rounded-2xl border border-[var(--primary-color)]/20 bg-[var(--primary-color)]/5 p-4 flex items-center justify-between text-xs text-[var(--text-secondary)] shadow-2xs"
          >
            <div class="flex items-center gap-2.5 min-w-0">
              <RobotOutlined class="text-[var(--primary-color)] text-base shrink-0" />
              <span>本实例尚未完成 AI 服务网关配置。配置完成后即可启用批量研报、文档 RAG 与事件聚合。</span>
            </div>
            <button
              type="button"
              class="text-xs font-bold text-[var(--primary-color)] hover:underline shrink-0 cursor-pointer ml-3"
              @click="router.push({ path: '/settings', query: { tab: 'ai-config' } })"
            >
              立即前往配置 →
            </button>
          </div>
          <p v-if="error" class="rounded-xl border border-rose-500/20 bg-rose-500/10 px-4 py-2 text-xs text-rose-500 font-medium">
            {{ error }}
          </p>
        <!-- 1. 批量总结 TAB -->
        <template v-if="tab === 'batch'">
          <!-- 任务启动与配置卡片 -->
          <section class="glass-card rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-5">
            <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-4">
              <div class="flex items-center gap-2.5">
                <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                  <FileTextOutlined />
                </div>
                <div>
                  <h3 class="text-sm font-bold text-[var(--text-primary)]">批量分析与聚合研报</h3>
                  <p class="text-xs text-[var(--text-muted)] mt-0.5">对当前选中频道或全量文章逐篇生成速览，并归纳提炼出核心重点</p>
                </div>
              </div>
              <span class="text-xs font-semibold px-2.5 py-1 rounded-full bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                范围：{{ feeds.title }}
              </span>
            </div>

            <div class="flex flex-wrap items-center justify-between gap-4">
              <div class="flex flex-wrap items-center gap-3">
                <div class="space-y-1">
                  <div class="text-[11px] text-[var(--text-muted)] font-medium">文章筛选范围</div>
                  <a-select
                    v-model:value="batchFilter"
                    :options="batchFilterOptions"
                    class="w-32"
                    data-testid="batch-filter"
                  />
                </div>
                <div class="space-y-1">
                  <div class="text-[11px] text-[var(--text-muted)] font-medium">分析篇数上限</div>
                  <a-select
                    v-model:value="batchLimit"
                    :options="batchLimitOptions"
                    class="w-32"
                    data-testid="batch-limit"
                  />
                </div>
              </div>

              <div class="flex items-end pt-2 sm:pt-0">
                <button
                  class="h-9 rounded-xl bg-[var(--primary-color)] px-5 text-xs font-bold text-white shadow-xs hover:opacity-90 active:scale-95 disabled:opacity-40 spring-transition cursor-pointer flex items-center gap-2"
                  :disabled="starting || jobRunning || !assistant.enabled"
                  data-testid="batch-start"
                  @click="startBatch"
                >
                  <LoadingOutlined v-if="jobRunning || starting" class="animate-spin" />
                  <ThunderboltOutlined v-else />
                  <span>{{ jobRunning ? '分析归纳中…' : '开始生成研报' }}</span>
                </button>
              </div>
            </div>

            <div class="text-[11px] text-[var(--text-muted)] bg-[var(--bg-surface-sunken)] p-3.5 rounded-xl border border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
              <span>💡 已缓存的摘要会自动复用，避免重复计费；最多分析 {{ batchLimit }} 篇最新资讯。</span>
              <span class="font-medium text-[var(--text-secondary)]">{{ feeds.scope === 'all' ? '全域视角' : feeds.scope === 'category' ? `分类「${feeds.category}」` : `频道「${feeds.title}」` }}</span>
            </div>
          </section>

          <!-- 任务执行与成果呈现卡片 -->
          <section v-if="job" class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4" data-testid="batch-job">
            <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <div class="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
                <span class="size-2 rounded-full" :class="jobRunning ? 'bg-[var(--primary-color)] animate-ping' : job.status === 'done' ? 'bg-[var(--primary-color)]' : 'bg-rose-500'" />
                <span>任务状态：{{ job.status === 'done' ? '分析完成' : job.status === 'failed' ? '任务失败' : job.status === 'cancelled' ? '已取消' : '正在处理中' }}</span>
              </div>
              <div class="flex items-center gap-3">
                <span class="font-mono text-xs font-semibold text-[var(--text-secondary)]">{{ job.progress }} / {{ job.total }} 篇</span>
                <button
                  v-if="job.result"
                  type="button"
                  class="flex items-center gap-1 text-xs text-[var(--primary-color)] hover:underline cursor-pointer font-medium"
                  @click="copyResult(job.result)"
                >
                  <CopyOutlined />
                  <span>复制研报</span>
                </button>
              </div>
            </div>

            <div class="h-2 overflow-hidden rounded-full bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
              <div class="h-full bg-[var(--primary-color)] rounded-full transition-all duration-300" :style="{ width: `${progressPercent}%` }" />
            </div>
            <p v-if="job.error" class="text-xs text-rose-500 font-medium">{{ job.error }}</p>

            <div v-if="job.result" class="whitespace-pre-wrap break-words rounded-xl bg-[var(--bg-surface-sunken)] p-4 text-xs leading-relaxed text-[var(--text-primary)] border border-[var(--border-subtle)]">
              {{ job.result }}
            </div>
          </section>

          <!-- 策略与架构特性卡片组 -->
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div class="p-4.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs space-y-1.5">
              <div class="text-xs font-bold text-[var(--text-primary)] flex items-center gap-1.5">
                <CheckCircleOutlined class="text-[var(--primary-color)]" />
                <span>增量语义缓存</span>
              </div>
              <p class="text-[11px] text-[var(--text-muted)] leading-relaxed">
                已生成过摘要的文章自动从本地重用，杜绝重复向大模型发起调用，节省算力与计费。
              </p>
            </div>
            <div class="p-4.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs space-y-1.5">
              <div class="text-xs font-bold text-[var(--text-primary)] flex items-center gap-1.5">
                <FileTextOutlined class="text-[var(--primary-color)]" />
                <span>深度综合速览</span>
              </div>
              <p class="text-[11px] text-[var(--text-muted)] leading-relaxed">
                提炼多篇资讯的核心论点与脉络，自动去粗取精，在数秒内构建高质量高管级阅读简报。
              </p>
            </div>
            <div class="p-4.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs space-y-1.5">
              <div class="text-xs font-bold text-[var(--text-primary)] flex items-center gap-1.5">
                <ThunderboltOutlined class="text-[var(--primary-color)]" />
                <span>后台离线托管</span>
              </div>
              <p class="text-[11px] text-[var(--text-muted)] leading-relaxed">
                任务在服务器端异步调度执行，切换到阅读列表或设置页也不会中断进度，随时回来查看。
              </p>
            </div>
          </div>
        </template>

        <!-- 2. 知识库 TAB -->
        <template v-else-if="tab === 'kb'">
          <!-- 知识库容量与文档导入卡片 -->
          <section class="glass-card rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
            <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-4">
              <div class="flex items-center gap-2.5">
                <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                  <BookOutlined />
                </div>
                <div>
                  <h3 class="text-sm font-bold text-[var(--text-primary)]">专属语义知识库管理</h3>
                  <p class="text-xs text-[var(--text-muted)] mt-0.5">上传参考文档或个人笔记构建专属 RAG 知识底座，为 AI 伴读注入精准事实</p>
                </div>
              </div>
              <span
                class="text-xs font-semibold px-2.5 py-1 rounded-full border"
                :class="kbTotal >= capacity && capacity > 0 ? 'bg-amber-500/10 text-amber-600 border-amber-500/20' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border-[var(--border-subtle)]'"
              >
                {{ kbTotal }} / {{ capacity }} 份 · {{ chunks }} 片段
              </span>
            </div>

            <p v-if="!kbEnabled" class="rounded-xl border border-dashed border-[var(--border-subtle)] p-4 text-xs text-[var(--text-muted)] bg-[var(--bg-surface-sunken)]">
              {{ kbReason || '本实例还没有配置向量模型，知识库不可用。' }}
            </p>

            <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
              <div class="flex items-center gap-3">
                <input
                  ref="uploadInput"
                  type="file"
                  accept=".txt,.md,.markdown,.pdf"
                  class="hidden"
                  data-testid="kb-file"
                  @change="upload"
                />
                <button
                  class="h-9 rounded-xl bg-[var(--primary-color)] px-4 text-xs font-bold text-white shadow-xs hover:opacity-90 active:scale-95 disabled:opacity-40 spring-transition cursor-pointer flex items-center gap-2"
                  :disabled="uploading || !kbEnabled"
                  data-testid="kb-upload"
                  @click="uploadInput?.click()"
                >
                  <LoadingOutlined v-if="uploading" class="animate-spin" />
                  <span v-else>+</span>
                  <span>{{ uploading ? '文档向量切片中…' : '上传文档' }}</span>
                </button>
                <span class="text-[11px] text-[var(--text-muted)]">
                  支持 txt / md / pdf，单文件 20MB 以内
                </span>
              </div>
            </div>
          </section>

          <!-- 语义向量检索器卡片 -->
          <section class="glass-card rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
            <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <div class="flex items-center gap-2.5">
                <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                  <SearchOutlined />
                </div>
                <div>
                  <h3 class="text-sm font-bold text-[var(--text-primary)]">跨文档向量检索测试</h3>
                  <p class="text-xs text-[var(--text-muted)] mt-0.5">输入自然语言问题检索最相关的段落片段与相似度评分</p>
                </div>
              </div>
            </div>

            <div class="flex gap-2.5">
              <input
                v-model="query"
                placeholder="在知识库全部切片中检索语义关联段落…"
                class="h-10 min-w-0 flex-1 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-4 text-xs text-[var(--text-primary)] outline-none focus:outline-none focus:border-[var(--primary-color)] focus:ring-2 focus:ring-[var(--primary-color)]/20 focus:bg-[var(--bg-surface-raised)] transition-all duration-200 placeholder:text-[var(--text-muted)]"
                data-testid="kb-query"
                @keydown.enter.prevent="search"
              />
              <button
                class="h-10 shrink-0 rounded-2xl bg-[var(--primary-color)] px-5 text-xs font-bold text-white shadow-xs hover:opacity-90 active:scale-95 disabled:opacity-40 spring-transition cursor-pointer flex items-center gap-1.5"
                :disabled="searching || !query.trim()"
                data-testid="kb-search-btn"
                @click="search"
              >
                <LoadingOutlined v-if="searching" class="animate-spin" />
                <SearchOutlined v-else />
                <span>检索</span>
              </button>
            </div>

            <!-- 检索命中结果 -->
            <div v-if="hits.length > 0" class="space-y-2.5 pt-2" data-testid="kb-hits">
              <div class="text-xs font-bold text-[var(--text-secondary)]">检索命中结果 ({{ hits.length }} 条)</div>
              <div
                v-for="hit in hits"
                :key="hit.chunk_id"
                class="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] p-3.5 shadow-2xs space-y-1.5"
              >
                <div class="flex items-center justify-between text-xs">
                  <span class="font-bold text-[var(--text-primary)]">{{ hit.document_title }} · 第 {{ hit.seq + 1 }} 段</span>
                  <span class="font-mono text-[11px] font-semibold px-2 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)]">
                    匹配度 {{ hit.score.toFixed(2) }}
                  </span>
                </div>
                <p class="text-xs text-[var(--text-secondary)] leading-relaxed line-clamp-3">{{ hit.text }}</p>
              </div>
            </div>
          </section>

          <!-- 已索引文档列表卡片 -->
          <section class="glass-card rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
            <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <div class="flex items-center gap-2.5">
                <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                  <FolderOutlined />
                </div>
                <div>
                  <h3 class="text-sm font-bold text-[var(--text-primary)]">已索引文档档案库 ({{ documents.length }})</h3>
                  <p class="text-xs text-[var(--text-muted)] mt-0.5">管理已成功切片和向量化的知识文档，支持随时预览片段或删除</p>
                </div>
              </div>
            </div>

            <p v-if="kbLoading" class="text-xs text-[var(--text-muted)] py-6 text-center">正在加载文档库…</p>
            <p v-else-if="documents.length === 0" class="rounded-xl border border-dashed border-[var(--border-subtle)] p-8 text-center text-xs text-[var(--text-muted)] bg-[var(--bg-surface-sunken)]">
              知识库还是空的。上传文档，或在阅读文章时点「加入知识库」。
            </p>

            <ul v-else class="space-y-2.5">
              <li
                v-for="doc in documents"
                :key="doc.id"
                class="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] p-3.5 shadow-2xs transition-colors hover:border-[var(--primary-color)]/40"
              >
                <div class="flex items-center gap-3">
                  <button class="min-w-0 flex-1 text-left cursor-pointer" @click="openDocument(doc)">
                    <p class="truncate text-xs font-bold text-[var(--text-primary)] hover:text-[var(--primary-color)] transition-colors">{{ doc.title }}</p>
                    <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
                      {{ doc.source_type === 'upload' ? '本地上传' : doc.source_type === 'article' ? '文章精选' : '个人笔记' }}
                      · {{ doc.chunk_count }} 个语义切片
                      <span v-if="doc.reason === 'favorite'"> · 来自收藏</span>
                    </p>
                  </button>
                  <button
                    class="h-7 px-2.5 rounded-lg text-xs font-semibold text-rose-500 hover:bg-rose-500/10 transition-colors cursor-pointer shrink-0"
                    @click="removeDocument(doc)"
                  >
                    删除
                  </button>
                </div>

                <ul v-if="selected?.id === doc.id" class="mt-3 space-y-1.5 border-t border-[var(--border-subtle)] pt-3">
                  <li
                    v-for="chunk in docChunks"
                    :key="chunk.seq"
                    :data-chunk-seq="chunk.seq"
                    class="rounded-lg bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] px-3 py-2 text-[11px] text-[var(--text-muted)] leading-relaxed"
                  >
                    <span class="font-bold text-[var(--primary-color)] mr-1.5">#{{ chunk.seq + 1 }}</span>
                    <span>{{ chunk.text.slice(0, 180) }}<span v-if="chunk.text.length > 180">…</span></span>
                  </li>
                </ul>
              </li>
            </ul>
          </section>
        </template>

        <!-- 3. 事件脉络 TAB -->
        <template v-else>
          <section class="glass-card rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-6 shadow-xs space-y-4">
            <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <div class="flex items-center gap-2.5">
                <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                  <ThunderboltOutlined />
                </div>
                <div>
                  <h3 class="text-sm font-bold text-[var(--text-primary)]">多源焦点事件聚类脉络</h3>
                  <p class="text-xs text-[var(--text-muted)] mt-0.5">基于语义嵌入与时间窗口算法，跨订阅源识别报道同一事件的跨信源热点</p>
                </div>
              </div>
            </div>

            <p v-if="!eventsEnabled" class="rounded-xl border border-dashed border-[var(--border-subtle)] p-4 text-xs text-[var(--text-muted)] bg-[var(--bg-surface-sunken)]">
              {{ eventsReason || '事件聚合功能未开启。' }}
            </p>
            <p v-if="eventsLoading" class="text-xs text-[var(--text-muted)] py-6 text-center">正在聚合事件热点…</p>
            <p v-else-if="events.length === 0" class="rounded-xl border border-dashed border-[var(--border-subtle)] py-8 text-center text-xs text-[var(--text-muted)] bg-[var(--bg-surface-sunken)]">
              最近没有多家来源报道同一事件。
            </p>

            <div v-for="(group, index) in events" :key="index" class="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] p-3.5 shadow-2xs transition-colors hover:border-[var(--primary-color)]/40">
              <button class="flex w-full items-start gap-2.5 text-left cursor-pointer" @click="toggleGroup(index)">
                <span class="mt-0.5 shrink-0 rounded-full bg-[var(--primary-color)]/10 px-2 py-0.5 text-[10px] font-semibold text-[var(--primary-color)] border border-[var(--primary-color)]/20">
                  {{ group.articles.length }} 家报道
                </span>
                <span class="min-w-0 flex-1 truncate text-xs font-semibold text-[var(--text-primary)]">{{ group.articles[0]?.title }}</span>
                <span class="shrink-0 text-xs text-[var(--text-muted)]">{{ expanded.has(index) ? '▾' : '▸' }}</span>
              </button>
              <ul v-if="expanded.has(index)" class="mt-2.5 space-y-1.5 border-t border-[var(--border-subtle)] pt-2.5">
                <li v-for="item in group.articles" :key="item.article_id" class="text-xs leading-normal">
                  <span class="text-[var(--text-muted)]">{{ item.feed_title }}</span>
                  <span class="mx-1 text-[var(--text-muted)]">·</span>
                  <span class="text-[var(--text-secondary)]">{{ item.title }}</span>
                </li>
              </ul>
            </div>
          </section>
        </template>
      </div>
    </main>
    </div>
  </div>
</template>
