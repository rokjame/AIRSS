<script setup lang="ts">
/**
 * 现代亚克力沉浸式文章顶部工具栏：
 * 包含 AI 智能摘要、双语翻译、离线语音朗读、上下文助手与知识库联动。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
  EllipsisOutlined,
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

/**
 * 「更多」菜单的开合。
 *
 * 正文列是用户拖出来的，最窄只有 420px。常用操作（提取全文、阅读模式、
 * 简繁、朗读、打开原文）放在顶栏，其余低频项收进菜单；顶栏按钮在容器
 * 窄于 @sm 时整组隐藏，此时同样的项会从菜单里出来，不会两头落空。
 */
const moreOpen = ref(false)
const moreEl = ref<HTMLElement | null>(null)

function closeMore(): void {
  moreOpen.value = false
}

function onDocumentPointerDown(event: PointerEvent): void {
  if (!moreOpen.value) return
  const el = moreEl.value
  if (el && !el.contains(event.target as Node)) closeMore()
}

onMounted(() => document.addEventListener('pointerdown', onDocumentPointerDown))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onDocumentPointerDown))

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
      高度与全站 PageHeader 基准线 h-14 (56px) 对齐——正文顶栏和列表顶栏
      并排站着，差 8px 会让人一眼看出没对齐。
      正文列宽度是用户拖出来的，420px 宽的列里十几个按钮一行放不下：
      常用的（提取全文、阅读模式、简繁、朗读、打开原文）只要有空间就直接露出，
      更窄时自动隐回「更多」菜单，菜单里始终保留全量入口。
    -->
    <div class="flex h-14 items-center justify-between gap-x-2 px-3 sm:px-4">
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
        整组 shrink-0、不换行；需要让位时让左边的作者名去截断，
        绝不把按钮挤到第二行。常用项按容器宽度逐级露出（@sm → @lg），
        收进去的那些在「更多」菜单里始终可用。
      -->
      <div class="flex shrink-0 items-center gap-1">
        <!--
          常用阅读操作：正文列够宽就直接露出来，不必每次展开「更多」。
          用容器查询而不是视口查询——列宽是用户拖的，和窗口宽度没关系。
        -->
        <div class="hidden items-center gap-0.5 @sm:flex">
          <a-tooltip v-if="article.url" :title="isFullFetched ? '重新提取全文' : '提取原网页全文'">
            <button
              type="button"
              class="grid size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)] disabled:opacity-40 disabled:cursor-not-allowed"
              :class="isFullFetched ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--primary-color)]'"
              :disabled="fetchingFullContent"
              :aria-label="isFullFetched ? '重新提取全文' : '提取全文'"
              data-testid="quick-fetch-full"
              @click="emit('fetchFullContent')"
            >
              <LoadingOutlined v-if="fetchingFullContent" class="animate-spin" />
              <CheckCircleOutlined v-else-if="isFullFetched" />
              <ThunderboltOutlined v-else />
            </button>
          </a-tooltip>

          <a-tooltip :title="viewModeTitle">
            <button
              type="button"
              class="hidden size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)] @sm:grid disabled:opacity-40"
              :class="effectiveViewMode === 'webpage' ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'"
              :disabled="viewModeSwitching"
              :aria-label="effectiveViewMode === 'webpage' ? '当前原网页，切回纯正文' : '当前纯正文，查看原网页'"
              data-testid="quick-view-mode"
              @click="toggleViewMode()"
            >
              <GlobalOutlined v-if="effectiveViewMode === 'webpage'" />
              <ReadOutlined v-else />
            </button>
          </a-tooltip>

          <a-tooltip :title="chineseVariantTitle">
            <button
              type="button"
              class="hidden size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)] @lg:grid"
              :class="settings.chineseVariant !== 'original' ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'"
              aria-label="简繁转换"
              data-testid="quick-chinese-toggle"
              @click="handleChineseToggle()"
            >
              <span class="text-[11px] font-bold leading-none">文</span>
            </button>
          </a-tooltip>

          <a-tooltip :title="canSpeak ? (speaking ? '停止朗读' : '朗读全文') : '当前正文无法朗读'">
            <button
              type="button"
              class="hidden size-8 place-items-center rounded-xl text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)] @lg:grid disabled:opacity-40 disabled:cursor-not-allowed"
              :class="speaking ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'"
              :disabled="!canSpeak"
              :aria-label="speaking ? '停止朗读' : '朗读全文'"
              data-testid="quick-speak"
              @click="speak()"
            >
              <SoundOutlined />
            </button>
          </a-tooltip>

          <a-tooltip v-if="article.url" title="打开原文（B）">
            <a
              :href="article.url"
              target="_blank"
              rel="noopener noreferrer"
              class="hidden size-8 place-items-center rounded-xl text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--primary-color)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)] @lg:grid"
              aria-label="打开原文"
              data-testid="quick-open-original"
            >
              <LinkOutlined />
            </a>
          </a-tooltip>
        </div>

        <div class="hidden h-4 w-[1px] bg-[var(--border-subtle)] mx-0.5 shrink-0 @sm:block" />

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
        </div>

        <!--
          更多：低频操作收进来。
          首行只保留每天都会点的几个，这样正文列再窄也不会掉到第二行。
        -->
        <div ref="moreEl" class="relative shrink-0">
          <a-tooltip title="更多操作">
            <button
              type="button"
              class="grid size-8 place-items-center rounded-xl text-xs text-[var(--text-secondary)] transition-colors hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] cursor-pointer border border-transparent hover:border-[var(--border-subtle)]"
              :class="moreOpen ? 'bg-[var(--bg-surface-sunken)] text-[var(--text-primary)] border-[var(--border-subtle)]' : ''"
              aria-label="更多操作"
              aria-haspopup="menu"
              :aria-expanded="moreOpen"
              data-testid="action-more"
              @click="moreOpen = !moreOpen"
            >
              <EllipsisOutlined class="text-sm" />
            </button>
          </a-tooltip>

          <div
            v-if="moreOpen"
            class="absolute right-0 top-9 z-40 w-56 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-1 shadow-lg"
            role="menu"
            data-testid="more-menu"
          >
            <!-- 提取原网页全文 -->
            <button
              v-if="article.url"
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              :disabled="fetchingFullContent"
              data-testid="action-fetch-full"
              @click="closeMore(); emit('fetchFullContent')"
            >
              <LoadingOutlined v-if="fetchingFullContent" class="animate-spin" />
              <CheckCircleOutlined v-else-if="isFullFetched" class="text-[var(--primary-color)]" />
              <ThunderboltOutlined v-else />
              <span class="flex-1">
                {{ fetchingFullContent ? '提取中…' : isFullFetched ? '重新提取全文' : '提取全文' }}
              </span>
              <span v-if="isFullFetched" class="text-[10px] text-[var(--text-muted)]">已就绪</span>
            </button>

            <!-- 阅读模式：抽取正文 / 原网页 -->
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
              :disabled="viewModeSwitching"
              :title="viewModeTitle"
              data-testid="action-view-mode"
              @click="closeMore(); toggleViewMode()"
            >
              <GlobalOutlined v-if="effectiveViewMode === 'webpage'" />
              <ReadOutlined v-else />
              <span class="flex-1">阅读模式</span>
              <span class="text-[10px] text-[var(--text-muted)]">
                {{ effectiveViewMode === 'webpage' ? '原网页' : '纯正文' }}
              </span>
            </button>

            <!-- 简繁转换 -->
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] cursor-pointer"
              :title="chineseVariantTitle"
              data-testid="action-chinese-toggle"
              @click="closeMore(); handleChineseToggle()"
            >
              <span class="grid size-3.5 place-items-center text-[10px] font-bold">文</span>
              <span class="flex-1">简繁转换</span>
              <span
                class="text-[10px] font-bold"
                :class="settings.chineseVariant !== 'original' ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)]'"
              >
                {{ chineseVariantLabel }}
              </span>
            </button>

            <!-- 语音朗读 -->
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              :disabled="!canSpeak"
              data-testid="action-speak"
              @click="closeMore(); speak()"
            >
              <SoundOutlined />
              <span class="flex-1">{{ speaking ? '停止播放' : '朗读全文' }}</span>
              <span v-if="speaking" class="text-[10px] text-[var(--primary-color)] font-semibold">
                {{ rate }}x
              </span>
            </button>

            <!-- 朗读倍速：只在朗读中出现 -->
            <button
              v-if="speaking"
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] cursor-pointer"
              data-testid="action-rate"
              @click="rate = rate === 1 ? 1.5 : rate === 1.5 ? 2 : 1; changeRate()"
            >
              <span class="grid size-3.5 place-items-center text-[10px] font-bold">×</span>
              <span class="flex-1">切换语速</span>
              <span class="text-[10px] font-mono text-[var(--text-muted)]">{{ rate }}x</span>
            </button>

            <!-- 加入知识库 -->
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--primary-color)] cursor-pointer"
              data-testid="action-kb"
              @click="closeMore(); addToKb()"
            >
              <DatabaseOutlined />
              <span class="flex-1">加入知识库</span>
            </button>

            <!-- AI 伴读面板 -->
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--primary-color)] cursor-pointer"
              data-testid="action-assistant-toggle"
              @click="closeMore(); toggleAssistant()"
            >
              <ThunderboltOutlined />
              <span class="flex-1">AI 伴读助手</span>
              <span class="text-[10px] text-[var(--text-muted)]">
                {{ ui.isMobile ? (ui.assistantOpen ? '已展开' : '已收起') : (ui.rightCollapsed ? '已收起' : '已展开') }}
              </span>
            </button>

            <!-- 打开原文 -->
            <a
              v-if="article.url"
              :href="article.url"
              target="_blank"
              rel="noopener noreferrer"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--primary-color)] cursor-pointer"
              data-testid="action-open-original"
              @click="closeMore()"
            >
              <LinkOutlined />
              <span class="flex-1">打开原文链接</span>
              <span class="text-[10px] text-[var(--text-muted)]">B</span>
            </a>

            <div class="my-1 h-[1px] bg-[var(--border-subtle)]" />

            <!-- 隐藏这篇 -->
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-rose-500 cursor-pointer"
              data-testid="action-hide"
              @click="closeMore(); emit('hide')"
            >
              <StopOutlined />
              <span class="flex-1">不再显示这篇</span>
              <span class="text-[10px] text-[var(--text-muted)]">H</span>
            </button>
          </div>
        </div>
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
