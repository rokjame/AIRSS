<script setup lang="ts">
/**
 * 现代亚克力沉浸式文章顶部工具栏：
 * 包含 AI 智能摘要、双语翻译、离线语音朗读、上下文助手与知识库联动。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  FileTextOutlined,
  TranslationOutlined,
  SoundOutlined,
  DatabaseOutlined,
  StarOutlined,
  StarFilled,
  ClockCircleOutlined,
  ClockCircleFilled,
  LinkOutlined,
  CopyOutlined,
  CloseOutlined,
  LoadingOutlined,
  ArrowLeftOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  ThunderboltOutlined,
  CheckCircleOutlined,
  GlobalOutlined,
  ReadOutlined,
  StopOutlined,
} from '@ant-design/icons-vue'
import { message, Popover as APopover, Tooltip as ATooltip } from 'ant-design-vue'

import { api, ApiError, type Article, type ArticleContent } from '@/api'
import ReaderStylePanel from '@/components/ReaderStylePanel.vue'
import { useAssistantStore } from '@/stores/assistant'
import { useFeedStore } from '@/stores/feed'
import { useSettingsStore } from '@/stores/settings'
import { useUiStore } from '@/stores/ui'
import { convertText } from '@/utils/chinese'
import { hasViewModeOverride, resolveViewMode } from '@/utils/viewMode'

const props = defineProps<{
  article: Article
  content: ArticleContent | null
  showBack?: boolean
  fetchingFullContent?: boolean
  /** 列表里还有更早的一篇可读。翻页由外面判断，工具栏只管显示与发事件。 */
  hasPrevious?: boolean
  hasNext?: boolean
}>()

const emit = defineEmits<{
  back: []
  fetchFullContent: []
  previous: []
  next: []
  hide: []
}>()

const feeds = useFeedStore()
const assistant = useAssistantStore()
const settings = useSettingsStore()
const ui = useUiStore()

const summary = ref('')
const summaryLoading = ref(false)
const summaryStreaming = ref(false)
const summaryError = ref('')
const summaryOpen = ref(false)
const summaryStarted = ref(false)
let summaryHandle: { stop: () => void } | null = null

const translation = ref('')
const translating = ref(false)
const translationError = ref('')
const translationOpen = ref(false)

const chineseVariantLabel = computed(() => {
  if (settings.chineseVariant === 'simplified') return '简'
  if (settings.chineseVariant === 'traditional') return '繁'
  return '简/繁'
})

const isFullFetched = computed(
  () => props.content?.source === 'fetch' && !props.content?.error && Boolean(props.content?.html),
)

/**
 * 当前这篇文章实际用的呈现方式。
 *
 * 订阅可以给单个源钉一个打开方式，空串才回落到全局设置。工具栏按钮
 * 改的是「这个源」，不是全局——用户在看某一篇时按下的切换，预期是
 * 「以后这个源都这样开」，而不是悄悄改掉所有源的默认值。
 */
const effectiveViewMode = computed(() =>
  resolveViewMode(feeds.subscriptions, props.article.feed_id, settings.readerViewMode),
)
const viewModeOverridden = computed(() =>
  hasViewModeOverride(feeds.subscriptions, props.article.feed_id),
)

const viewModeTitle = computed(() => {
  const scopeNote = viewModeOverridden.value ? '（仅此订阅源）' : '（跟随全局设置）'
  return effectiveViewMode.value === 'webpage'
    ? `当前显示原网页快照${scopeNote}，点击切回纯正文`
    : `当前按抽取正文排版${scopeNote}，点击查看原网页`
})

const viewModeSwitching = ref(false)
const stylePanelOpen = ref(false)

async function toggleViewMode(): Promise<void> {
  if (viewModeSwitching.value) return
  const next = effectiveViewMode.value === 'webpage' ? 'rendered' : 'webpage'
  if (next === 'webpage' && !props.article.url) {
    message.info('这篇文章没有原文链接，只能看抽取正文')
    return
  }

  viewModeSwitching.value = true
  try {
    await api.updateSubscription(props.article.feed_id, { view_mode: next })
    // 就地更新，避免整表重拉导致列表滚动位置丢失
    const sub = feeds.subscriptions.find((item) => item.feed_id === props.article.feed_id)
    if (sub) {
      sub.view_mode = next
    } else {
      // 订阅列表还没加载到时（例如直接打开分享链接），补一次，
      // 否则本地没有覆盖值，界面会立刻回落到全局模式，看起来像没生效
      await feeds.loadSubscriptions()
    }
    message.success(
      next === 'webpage'
        ? '已切换到原网页模式（该订阅源以后都用这种方式打开）'
        : '已切换到纯正文模式（该订阅源以后都用这种方式打开）',
    )
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '切换阅读方式失败')
  } finally {
    viewModeSwitching.value = false
  }
}

const chineseVariantTitle = computed(() => {
  if (settings.chineseVariant === 'simplified') return '简繁转换：当前已转简体（点击切换）'
  if (settings.chineseVariant === 'traditional') return '简繁转换：当前已转繁体（点击切换）'
  return '简繁转换（当前原网页，点击一键切换）'
})

const displayAuthor = computed(() => {
  const author = (props.article.author ?? '').trim()
  return author ? convertText(author, settings.chineseVariant) : ''
})

function handleChineseToggle(): void {
  const sample = `${props.article.title || ''} ${props.content?.text || ''}`
  settings.toggleChineseVariant(sample)
  message.success(
    settings.chineseVariant === 'simplified'
      ? '已切换为简体中文'
      : settings.chineseVariant === 'traditional'
        ? '已切换为繁体中文'
        : '已恢复原网页文字',
  )
}

const speaking = ref(false)
const rate = ref(1)

const canSpeak = computed(
  () => typeof window !== 'undefined' && 'speechSynthesis' in window && speechText.value.length > 0,
)

const speechText = computed(() => {
  let raw = ''
  if (props.content?.text) raw = props.content.text
  else if (props.content?.html) raw = stripTags(props.content.html)
  else raw = props.article.summary ?? ''
  return convertText(raw, settings.chineseVariant)
})

function stripTags(html: string): string {
  const holder = document.createElement('div')
  holder.innerHTML = html
  return holder.textContent ?? ''
}

async function toggleSummary(): Promise<void> {
  if (summaryOpen.value) {
    summaryOpen.value = false
    stopSummary()
    return
  }
  summaryOpen.value = true
  if (summary.value || summaryLoading.value) return

  summaryLoading.value = true
  summaryStreaming.value = true
  summaryStarted.value = false
  summaryError.value = ''
  summary.value = ''

  summaryHandle = assistant.summarizeStream(props.article.id, {
    onChunk: (piece) => {
      if (!summaryStarted.value) {
        summaryStarted.value = true
        summaryLoading.value = false
      }
      summary.value += piece
    },
    onDone: (text) => {
      summaryStreaming.value = false
      summaryLoading.value = false
      summaryHandle = null
      if (!summaryStarted.value) {
        summaryError.value = text || '本实例还没有配置 AI 服务。'
      }
    },
    onError: (msg) => {
      summaryStreaming.value = false
      summaryLoading.value = false
      summaryHandle = null
      summaryError.value = msg
    },
  })
}

function stopSummary(): void {
  if (!summaryHandle) return
  summaryHandle.stop()
  summaryHandle = null
  summaryStreaming.value = false
  summaryLoading.value = false
}

async function toggleTranslation(): Promise<void> {
  if (translationOpen.value) {
    translationOpen.value = false
    return
  }
  translationOpen.value = true
  if (translation.value || translating.value) return

  translating.value = true
  translationError.value = ''
  try {
    const targetLang = settings.aiTargetLanguage || 'zh-CN'
    const result = await api.translate(props.article.id, targetLang)
    translation.value = result.text
  } catch (err) {
    translationError.value = err instanceof ApiError ? err.message : '翻译失败，请检查 AI 服务配置'
  } finally {
    translating.value = false
  }
}

function speak(): void {
  if (!canSpeak.value) return
  if (speaking.value) {
    window.speechSynthesis.cancel()
    speaking.value = false
    return
  }
  const utterance = new SpeechSynthesisUtterance(speechText.value)
  utterance.rate = rate.value
  utterance.onend = () => {
    speaking.value = false
  }
  utterance.onerror = () => {
    speaking.value = false
  }
  speaking.value = true
  window.speechSynthesis.speak(utterance)
}

function changeRate(): void {
  if (!speaking.value) return
  window.speechSynthesis.cancel()
  speaking.value = false
  speak()
}

function toggleAssistant(): void {
  assistant.setArticle(props.article.id)
  assistant.setContext('article')
  if (ui.isMobile) {
    ui.assistantOpen = !ui.assistantOpen
    return
  }
  ui.toggleRight()
}

async function addToKb(): Promise<void> {
  try {
    await api.kbAddArticle(props.article.id)
    message.success('已成功加入知识库')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '加入知识库失败')
  }
}

function copyText(val: string): void {
  navigator.clipboard.writeText(val)
  message.success('已复制到剪贴板')
}

async function toggleRead(): Promise<void> {
  try {
    await feeds.markRead(props.article, !props.article.is_read)
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '操作失败')
  }
}

watch(
  () => props.article.id,
  () => {
    if (speaking.value) {
      window.speechSynthesis.cancel()
      speaking.value = false
    }
    stopSummary()
    summary.value = ''
    summaryOpen.value = false
    summaryError.value = ''
    translation.value = ''
    translationOpen.value = false
    translationError.value = ''
  },
)

onBeforeUnmount(() => {
  if (speaking.value) window.speechSynthesis.cancel()
  stopSummary()
})
</script>

<template>
  <div class="@container border-b border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]">
    <!--
      沉浸式阅读器顶栏。
      正文列宽度是用户拖出来的，420px 宽的列里十几个图标按钮一行放不下。
      固定 h-14 会把最后一个按钮裁掉，所以改成 min-h-14 + 允许换行：窄列时
      自动落成两行，一个按钮都不会丢。
    -->
    <div class="flex min-h-14 flex-wrap items-center justify-between gap-x-2 gap-y-1 px-3 py-1.5 sm:px-4">
      <!-- 左侧：返回按钮 (移动端) 或 作者信息 (桌面端) -->
      <div class="flex items-center gap-2 min-w-0">
        <a-tooltip title="返回列表">
          <button
            v-if="props.showBack || ui.isMobile"
            class="flex size-9 shrink-0 items-center justify-center rounded-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] active:scale-95 spring-transition cursor-pointer"
            aria-label="返回列表"
            data-testid="reader-back"
            @click="emit('back')"
          >
            <ArrowLeftOutlined class="text-base" />
          </button>
        </a-tooltip>

        <!-- 顶栏仅展示作者：无作者则优雅留空 -->
        <div v-if="displayAuthor" class="flex min-w-0 items-center">
          <a-tooltip :title="`作者：${displayAuthor}`">
            <span
              class="truncate text-xs font-medium text-[var(--text-muted)] max-w-[180px] sm:max-w-[240px] select-none"
            >
              {{ displayAuthor }}
            </span>
          </a-tooltip>
        </div>

        <!-- 上下篇：列表顺序里的相邻一篇，跨分页也能走 -->
        <div class="ml-1 flex items-center gap-0.5">
          <a-tooltip :title="props.hasPrevious ? '上一篇（快捷键 K）' : '已经是第一篇'">
            <button
              type="button"
              class="flex size-7 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] active:scale-95 spring-transition cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed disabled:hover:bg-transparent"
              :disabled="!props.hasPrevious"
              aria-label="上一篇"
              data-testid="action-previous"
              @click="emit('previous')"
            >
              <ArrowUpOutlined class="text-xs" />
            </button>
          </a-tooltip>
          <a-tooltip :title="props.hasNext ? '下一篇（快捷键 J）' : '已经是最后一篇'">
            <button
              type="button"
              class="flex size-7 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] active:scale-95 spring-transition cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed disabled:hover:bg-transparent"
              :disabled="!props.hasNext"
              aria-label="下一篇"
              data-testid="action-next"
              @click="emit('next')"
            >
              <ArrowDownOutlined class="text-xs" />
            </button>
          </a-tooltip>
        </div>

        <!--
          阅读排版快捷面板。放在左侧这一组：右侧是 shrink-0 的固定按钮组，
          塞进去会把最后一个按钮挤出可视区；左侧有 min-w-0 + 作者名截断，
          多一个 28px 按钮只会让作者名早一点省略。
        -->
        <a-popover
          v-model:open="stylePanelOpen"
          trigger="click"
          placement="bottomLeft"
          :overlay-inner-style="{ padding: '14px', borderRadius: '14px' }"
        >
          <template #content>
            <ReaderStylePanel />
          </template>
          <a-tooltip>
            <template #title>排版（字号、行高、栏宽）</template>
            <button
              type="button"
              class="flex size-7 shrink-0 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] active:scale-95 spring-transition cursor-pointer"
              :class="stylePanelOpen ? 'bg-[var(--bg-surface-sunken)] text-[var(--text-primary)]' : ''"
              aria-label="排版设置"
              data-testid="action-style-panel"
            >
              <span class="text-[11px] font-semibold leading-none">Aa</span>
            </button>
          </a-tooltip>
        </a-popover>
      </div>

      <!--
        右侧：操作按钮组。
        用容器查询决定是否显示文字标签——正文列宽度是用户拖出来的，和视口宽度无关。
        列窄到放不下一行时（@max-5xl）整组独占第二行，避免和作者名挤在同一行里
        只塞进去三个按钮、剩下八个掉到下一行那种半吊子状态。
      -->
      <div class="flex flex-wrap items-center gap-1 @max-5xl:w-full">
        <!-- AI 摘要 -->
        <a-tooltip :title="summaryOpen ? '收起 AI 摘要' : '生成 AI 摘要'">
          <button
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 py-1.5 text-xs font-medium spring-transition active:scale-95 cursor-pointer shadow-2xs"
            :class="
              summaryOpen
                ? 'bg-[var(--primary-color)] text-white shadow-xs'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border border-transparent hover:border-[var(--border-subtle)]'
            "
            data-testid="action-summary"
            @click="toggleSummary"
          >
            <LoadingOutlined v-if="summaryStreaming" />
            <FileTextOutlined v-else />
            <span class="hidden @5xl:inline">{{ summaryStreaming ? '摘要生成中…' : 'AI 摘要' }}</span>
          </button>
        </a-tooltip>

        <!-- AI 翻译 -->
        <a-tooltip :title="translationOpen ? '收起全文翻译' : '翻译为目标语言'">
          <button
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 py-1.5 text-xs font-medium spring-transition active:scale-95 cursor-pointer shadow-2xs"
            :class="
              translationOpen
                ? 'bg-[var(--primary-color)] text-white shadow-xs'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border border-transparent hover:border-[var(--border-subtle)]'
            "
            data-testid="action-translate"
            @click="toggleTranslation"
          >
            <LoadingOutlined v-if="translating" />
            <TranslationOutlined v-else />
            <span class="hidden @5xl:inline">{{ translating ? '翻译中…' : '全文翻译' }}</span>
          </button>
        </a-tooltip>

        <!-- 提取原网页全文 -->
        <a-tooltip v-if="article.url" :title="isFullFetched ? '原网页全文已就绪（点击重新提取）' : '提取原网页全文（免跳转阅读）'">
          <button
            type="button"
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 py-1.5 text-xs font-medium spring-transition active:scale-95 cursor-pointer shadow-2xs"
            :class="
              isFullFetched
                ? 'border border-[var(--primary-color)]/30 bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold shadow-xs'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border border-transparent hover:border-[var(--border-subtle)]'
            "
            data-testid="action-fetch-full"
            :disabled="fetchingFullContent"
            @click="emit('fetchFullContent')"
          >
            <LoadingOutlined v-if="fetchingFullContent" class="animate-spin" />
            <ThunderboltOutlined v-else-if="!isFullFetched" />
            <CheckCircleOutlined v-else />
            <span class="hidden @5xl:inline">{{ fetchingFullContent ? '提取中…' : isFullFetched ? '已提取全文' : '提取全文' }}</span>
          </button>
        </a-tooltip>

        <!-- 阅读模式切换：抽取正文 / 原网页 -->
        <a-tooltip :title="viewModeTitle">
          <button
            type="button"
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 py-1.5 text-xs font-medium spring-transition active:scale-95 cursor-pointer shadow-2xs"
            :class="
              effectiveViewMode === 'webpage'
                ? 'border border-[var(--primary-color)]/30 bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold shadow-xs'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border border-transparent hover:border-[var(--border-subtle)]'
            "
            :disabled="viewModeSwitching"
            data-testid="action-view-mode"
            @click="toggleViewMode"
          >
            <GlobalOutlined v-if="effectiveViewMode === 'webpage'" />
            <ReadOutlined v-else />
            <span class="hidden @5xl:inline">{{ effectiveViewMode === 'webpage' ? '原网页' : '纯正文' }}</span>
          </button>
        </a-tooltip>

        <!-- 简繁转换精简小按钮 -->
        <a-tooltip :title="chineseVariantTitle">
          <button
            type="button"
            class="inline-flex shrink-0 items-center justify-center rounded-lg px-2 py-1 text-xs font-bold spring-transition active:scale-95 cursor-pointer shadow-2xs"
            :class="
              settings.chineseVariant !== 'original'
                ? 'border border-[var(--primary-color)]/40 bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border border-[var(--border-subtle)]'
            "
            data-testid="action-chinese-toggle"
            @click="handleChineseToggle"
          >
            <span>{{ chineseVariantLabel }}</span>
          </button>
        </a-tooltip>

        <!-- 语音朗读 -->
        <a-tooltip :title="canSpeak ? (speaking ? '停止播放' : '朗读全文') : '当前浏览器不支持朗读'">
          <button
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 py-1.5 text-xs font-medium spring-transition active:scale-95 cursor-pointer shadow-2xs"
            :class="
              speaking
                ? 'bg-[var(--primary-color)] text-white shadow-xs font-semibold'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] disabled:opacity-40 border border-transparent hover:border-[var(--border-subtle)]'
            "
            :disabled="!canSpeak"
            data-testid="action-speak"
            @click="speak"
          >
            <SoundOutlined />
            <span class="hidden @5xl:inline">{{ speaking ? '停止播放' : '朗读' }}</span>
          </button>
        </a-tooltip>

        <!-- 朗读倍速 -->
        <a-tooltip v-if="speaking" title="切换语速">
          <button
            class="shrink-0 whitespace-nowrap rounded-lg px-2 py-1 text-xs font-mono text-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
            data-testid="action-rate"
            @click="rate = rate === 1 ? 1.5 : rate === 1.5 ? 2 : 1; changeRate()"
          >
            {{ rate }}x
          </button>
        </a-tooltip>

        <!-- 加入知识库 -->
        <a-tooltip title="加入知识库">
          <button
            class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--primary-color)] spring-transition active:scale-95 cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
            data-testid="action-kb"
            @click="addToKb"
          >
            <DatabaseOutlined />
            <span class="hidden @5xl:inline">加入知识库</span>
          </button>
        </a-tooltip>

        <!-- 分隔线 -->
        <div class="h-4 w-[1px] bg-[var(--border-subtle)] mx-0.5 shrink-0" />

        <!-- 快速标星与稍后读 -->
        <div class="flex shrink-0 items-center gap-1">
          <a-tooltip :title="article.is_favorite ? '取消收藏（S）' : '收藏（S）'">
            <button
              class="grid size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
              :class="article.is_favorite ? 'text-amber-500' : 'text-[var(--text-muted)] hover:text-amber-500'"
              :aria-label="article.is_favorite ? '取消收藏' : '收藏'"
              data-testid="action-favorite"
              @click="feeds.toggleFavorite(article)"
            >
              <StarFilled v-if="article.is_favorite" />
              <StarOutlined v-else />
            </button>
          </a-tooltip>

          <a-tooltip :title="article.is_read_later ? '取消稍后读（T）' : '稍后读（T）'">
            <button
              class="grid size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
              :class="article.is_read_later ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--primary-color)]'"
              :aria-label="article.is_read_later ? '取消稍后读' : '稍后读'"
              data-testid="action-read-later"
              @click="feeds.toggleReadLater(article)"
            >
              <ClockCircleFilled v-if="article.is_read_later" />
              <ClockCircleOutlined v-else />
            </button>
          </a-tooltip>

          <a-tooltip :title="article.is_read ? '标为未读（M）' : '标为已读（M）'">
            <button
              class="grid size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
              :class="article.is_read ? 'text-emerald-500' : 'text-[var(--text-muted)] hover:text-emerald-500'"
              :aria-label="article.is_read ? '标为未读' : '标为已读'"
              data-testid="action-read-toggle"
              @click="toggleRead"
            >
              <CheckCircleOutlined v-if="article.is_read" />
              <ReadOutlined v-else />
            </button>
          </a-tooltip>

          <a-tooltip v-if="article.url" title="打开原文链接（B）">
            <a
              :href="article.url"
              target="_blank"
              rel="noopener noreferrer"
              class="grid size-8 place-items-center rounded-xl text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
            >
              <LinkOutlined />
            </a>
          </a-tooltip>

          <a-tooltip title="不再显示这篇（H）">
            <button
              class="grid size-8 place-items-center rounded-xl text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface-sunken)] hover:text-rose-500 cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
              aria-label="隐藏这篇"
              data-testid="action-hide"
              @click="emit('hide')"
            >
              <StopOutlined />
            </button>
          </a-tooltip>
        </div>

        <!-- 分隔线 -->
        <div class="h-4 w-[1px] bg-[var(--border-subtle)] mx-0.5 shrink-0" />

        <!-- AI 伴读展开联动按钮 -->
        <a-tooltip :title="ui.rightCollapsed ? '展开 AI 伴读助手 (Ctrl+J)' : '收起 AI 伴读助手'">
          <button
            type="button"
            class="group relative inline-flex items-center justify-center shrink-0 gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-semibold spring-transition cursor-pointer shadow-xs"
            :class="[
              ui.isMobile
                ? (ui.assistantOpen ? 'bg-[var(--primary-color)] text-white border-transparent' : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)]')
                : (!ui.rightCollapsed ? 'bg-[var(--primary-color)] text-white border-transparent' : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--primary-color)]/40 hover:bg-[var(--primary-color)]/5')
            ]"
            data-testid="action-assistant-toggle"
            @click="toggleAssistant"
          >
            <ThunderboltOutlined class="text-xs" />
            <span class="hidden @5xl:inline">AI 伴读</span>
          </button>
        </a-tooltip>
      </div>
    </div>

    <!-- 内联 AI 摘要卡片 -->
    <div
      v-if="summaryOpen"
      class="m-3 rounded-2xl border border-[color-mix(in_srgb,var(--primary-color)_30%,var(--border-subtle))] bg-[color-mix(in_srgb,var(--primary-color)_5%,var(--bg-surface-raised))] p-4 shadow-xs spring-transition"
    >
      <div class="flex items-center justify-between mb-2.5">
        <div class="flex items-center gap-2">
          <div class="size-6 rounded-lg bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] flex items-center justify-center text-xs">
            <FileTextOutlined />
          </div>
          <span class="text-xs font-bold text-[var(--text-primary)]">AI 结构化摘要</span>
          <span v-if="summaryStreaming" class="text-[10px] text-[var(--text-muted)] animate-pulse">
            正在流式输出…
          </span>
        </div>
        <div class="flex items-center gap-2">
          <button
            v-if="summaryStreaming"
            class="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] px-2 py-0.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] cursor-pointer"
            @click="stopSummary"
          >
            停止
          </button>
          <a-tooltip v-if="summary" title="复制摘要">
            <button
              class="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] p-1 rounded-lg hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
              aria-label="复制摘要"
              @click="copyText(summary)"
            >
              <CopyOutlined />
            </button>
          </a-tooltip>
          <a-tooltip title="收起摘要">
            <button
              class="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] p-1 rounded-lg hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
              aria-label="收起摘要"
              @click="summaryOpen = false"
            >
              <CloseOutlined />
            </button>
          </a-tooltip>
        </div>
      </div>

      <div v-if="summaryLoading" class="text-xs text-[var(--text-muted)] py-2 flex items-center gap-2">
        <LoadingOutlined class="text-[var(--primary-color)]" />
        <span>正在阅读原文并提炼核心要点…</span>
      </div>

      <div
        v-else-if="summary"
        class="text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap font-sans bg-[var(--bg-surface-sunken)] p-3 rounded-xl border border-[var(--border-subtle)]"
      >
        {{ summary }}<span v-if="summaryStreaming" class="text-[var(--text-muted)] ds-loading">·</span>
      </div>

      <div v-else-if="summaryError" class="text-xs text-rose-500 py-1">
        {{ summaryError }}
      </div>
    </div>

    <!-- 内联全文翻译卡片 -->
    <div
      v-if="translationOpen"
      class="m-3 rounded-2xl border border-[color-mix(in_srgb,var(--primary-color)_30%,var(--border-subtle))] bg-[color-mix(in_srgb,var(--primary-color)_5%,var(--bg-surface-raised))] p-4 shadow-xs spring-transition"
    >
      <div class="flex items-center justify-between mb-2.5">
        <div class="flex items-center gap-2">
          <div class="size-6 rounded-lg bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] flex items-center justify-center text-xs">
            <TranslationOutlined />
          </div>
          <span class="text-xs font-bold text-[var(--text-primary)]">
            AI 译文 ({{ settings.aiTargetLanguage }})
          </span>
        </div>
        <div class="flex items-center gap-2">
          <a-tooltip v-if="translation" title="复制译文">
            <button
              class="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] p-1 rounded-lg hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
              aria-label="复制译文"
              @click="copyText(translation)"
            >
              <CopyOutlined />
            </button>
          </a-tooltip>
          <a-tooltip title="收起译文">
            <button
              class="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] p-1 rounded-lg hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
              aria-label="收起译文"
              @click="translationOpen = false"
            >
              <CloseOutlined />
            </button>
          </a-tooltip>
        </div>
      </div>

      <div v-if="translating" class="text-xs text-[var(--text-muted)] py-2 flex items-center gap-2">
        <LoadingOutlined class="text-[var(--primary-color)]" />
        <span>正在逐段翻译原文…</span>
      </div>

      <div
        v-else-if="translation"
        class="text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap font-sans bg-[var(--bg-surface-sunken)] p-3 rounded-xl border border-[var(--border-subtle)]"
      >
        {{ translation }}
      </div>

      <div v-else-if="translationError" class="text-xs text-rose-500 py-1">
        {{ translationError }}
      </div>
    </div>
  </div>
</template>
