<script setup lang="ts">
/**
 * 现代自然流式卡片文章列表。
 *
 * 采用自适应高度的独立流式卡片，根据图文内容自然撑开高度；
 * 严格落实 design.md 黄金排版规范（16px 内边距、14px 模块留白），
 * 彻底消除文字横切、削顶、重叠以及无边距挤压问题。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  StarOutlined,
  StarFilled,
  ClockCircleOutlined,
  ClockCircleFilled,
  ReadOutlined,
  LoadingOutlined,
  CheckOutlined,
  EyeInvisibleOutlined,
  ExportOutlined,
} from '@ant-design/icons-vue'
import { Skeleton as ASkeleton, Tooltip as ATooltip, message } from 'ant-design-vue'

import type { Article } from '@/api'
import { useFeedStore } from '@/stores/feed'
import { useSettingsStore } from '@/stores/settings'
import { useUiStore } from '@/stores/ui'
import { convertText } from '@/utils/chinese'
import { excerptAround, highlightSegments } from '@/utils/highlight'
import { hoverEnd, hoverReset, hoverStart } from '@/utils/hoverPrefetch'

const props = defineProps<{ articles: Article[]; loading?: boolean; loadingMore?: boolean }>()
const emit = defineEmits<{ open: [Article]; loadMore: [] }>()

const ui = useUiStore()
const feeds = useFeedStore()
const settings = useSettingsStore()

const failedImages = ref<Set<number>>(new Set())

/** 卡片上最多显示几个标签，超出的折成 +N */
const MAX_TAGS = 3

/**
 * 卡片上要显示的标签。
 *
 * 标签名是模型抽出来的短语，偶尔会带首尾空白或重复，这里顺手收拾一下；
 * 超过 MAX_TAGS 的部分不摆出来，但保住 title 里的全量，鼠标悬停能看到。
 */
function visibleTags(article: Article): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const raw of article.tags ?? []) {
    const name = raw.trim()
    if (!name || seen.has(name)) continue
    seen.add(name)
    out.push(name)
    if (out.length >= MAX_TAGS) break
  }
  return out
}

/**
 * 点标签筛选。
 *
 * 再点当前标签等于取消——用户点到同一个胶囊上多半是想退回去，
 * 再让他去找列表头的「清除」是多余的一步。
 */
function pickTag(name: string): void {
  void feeds.setView({ tag: feeds.tag === name ? '' : name })
}

/**
 * 这条是否该淡出。
 *
 * 已读 + 开了开关 + 当前没在阅读它。选中那一篇必须保持全亮：
 * 用户正在读的东西被调暗，比"没淡出"更让人困惑。
 */
function isFaded(article: Article): boolean {
  if (!settings.fadeRead) return false
  if (!article.is_read) return false
  return !(feeds.openArticleId === article.id && !ui.isMobile)
}

function handleImageError(id: number): void {
  const next = new Set(failedImages.value)
  next.add(id)
  failedImages.value = next
}

/**
 * 获取文章封面主图：优先使用 article.image_url，保底从 summary 的 HTML img 标签中提取
 */
function getArticleImage(article: Article): string | null {
  if (article.image_url && article.image_url.trim()) {
    return article.image_url.trim()
  }
  if (article.summary) {
    const match = article.summary.match(/<img[^>]+src=["']([^"']+)["']/i)
    if (match && match[1] && match[1].trim()) {
      return match[1].trim()
    }
  }
  return null
}

function getDisplayTitle(article: Article): string {
  return convertText(article.title, settings.chineseVariant)
}

function getDisplayFeedTitle(article: Article): string {
  return convertText(article.feed_title || '订阅源', settings.chineseVariant)
}

function getDisplaySummary(article: Article): string {
  const clean = cleanSummary(article.title, article.summary)
  const windowed = excerptAround(clean, feeds.searchQuery)
  return convertText(windowed, settings.chineseVariant)
}

/** 标题的命中片段：搜索词非空时切成多段，模板里逐段决定要不要包 <mark> */
function titleSegments(article: Article) {
  return highlightSegments(getDisplayTitle(article), feeds.searchQuery)
}

function summarySegments(article: Article) {
  return highlightSegments(getDisplaySummary(article), feeds.searchQuery)
}

const viewport = ref<HTMLElement | null>(null)

function onScroll(): void {
  const element = viewport.value
  if (!element) return
  // 距底部不足 300px 时拉取下一页；键集分页平滑增量加载
  if (element.scrollHeight - element.scrollTop - element.clientHeight < 300) {
    emit('loadMore')
  }
}

// 换视图时回到顶部
watch(
  () => feeds.articles.length,
  (length, previous) => {
    if (length > 0 && previous === 0) {
      if (viewport.value) viewport.value.scrollTop = 0
    }
  },
)

/** 右键菜单的状态：菜单开在哪儿、对着哪一篇 */
interface MenuState {
  article: Article
  x: number
  y: number
}

const menu = ref<MenuState | null>(null)
const menuElement = ref<HTMLElement | null>(null)

/**
 * 菜单宽度按最长那一项估的。右边缘触发时向左翻，避免菜单跑出窗口。
 * 高度同理，底部翻上去。
 */
const MENU_WIDTH = 208
const MENU_HEIGHT = 300

function openMenu(event: MouseEvent, article: Article): void {
  event.preventDefault()
  const x = Math.min(event.clientX, Math.max(8, window.innerWidth - MENU_WIDTH))
  const y = Math.min(event.clientY, Math.max(8, window.innerHeight - MENU_HEIGHT))
  menu.value = { article, x, y }
}

/**
 * 悬停预取只对桌面端有意义。
 *
 * 触屏没有「悬停」这个状态，移动端的 mouseenter 常常是点击带出来的，
 * 绑上去等于替用户多抓一次外站。
 */
function onRowEnter(article: Article): void {
  if (ui.isMobile) return
  hoverStart(article.id)
}

function closeMenu(): void {
  menu.value = null
}

function onDocumentPointerDown(event: MouseEvent): void {
  if (!menu.value) return
  const element = menuElement.value
  if (element && event.target instanceof Node && element.contains(event.target)) return
  closeMenu()
}

function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') closeMenu()
}

function onWindowChange(): void {
  closeMenu()
}

/** 菜单里每一项都先关菜单再干活：留在原地会让它盖住操作结果 */
async function runMenuAction(action: () => Promise<void> | void): Promise<void> {
  const current = menu.value
  closeMenu()
  if (!current) return
  try {
    await action()
  } catch (exc) {
    message.error(exc instanceof Error ? exc.message : '操作失败')
  }
}

async function menuToggleRead(): Promise<void> {
  const current = menu.value
  if (!current) return
  await runMenuAction(() => feeds.markRead(current.article, !current.article.is_read))
}

async function menuToggleFavorite(): Promise<void> {
  const current = menu.value
  if (!current) return
  await runMenuAction(() => feeds.toggleFavorite(current.article))
}

async function menuToggleReadLater(): Promise<void> {
  const current = menu.value
  if (!current) return
  await runMenuAction(() => feeds.toggleReadLater(current.article))
}

async function menuHide(): Promise<void> {
  const current = menu.value
  if (!current) return
  await runMenuAction(() => feeds.hide(current.article))
}

/** 「此条以下全读」= 列表里这条以及更早的文章 */
async function menuMarkBelow(): Promise<void> {
  const current = menu.value
  if (!current) return
  await runMenuAction(async () => {
    const marked = await feeds.markAllRead({ articleId: current.article.id, direction: 'before' })
    message.success(marked > 0 ? `已把这条及以下 ${marked} 篇标为已读` : '这里没有未读文章')
  })
}

/** 「此条以上全读」= 列表里这条以及更新的文章 */
async function menuMarkAbove(): Promise<void> {
  const current = menu.value
  if (!current) return
  await runMenuAction(async () => {
    const marked = await feeds.markAllRead({ articleId: current.article.id, direction: 'after' })
    message.success(marked > 0 ? `已把这条及以上 ${marked} 篇标为已读` : '这里没有未读文章')
  })
}

function menuOpenOriginal(): void {
  const current = menu.value
  closeMenu()
  if (!current?.article.url) return
  window.open(current.article.url, '_blank', 'noopener,noreferrer')
}

onMounted(() => {
  document.addEventListener('mousedown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('resize', onWindowChange)
  window.addEventListener('blur', onWindowChange)
})

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('resize', onWindowChange)
  window.removeEventListener('blur', onWindowChange)
})

// 列表换了一批（切视图、搜索、刷新）就把菜单关掉：
// 它指向的文章可能已经不在列表里了
watch(
  () => feeds.articles,
  () => closeMenu(),
)

onBeforeUnmount(hoverReset)

function timeLabel(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = Date.now()
  const diff = now - date.getTime()
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}小时前`
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)}天前`
  return date.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
}

/**
 * 净化并提取摘要：
 * 1. 过滤 HTML 标签、实体与多余空白；
 * 2. 避免摘要与标题完全相同产生无意义重复；
 * 3. 避免摘要以标题开头产生多余前缀。
 */
function cleanSummary(title: string | null | undefined, summary: string | null | undefined): string {
  if (!summary) return ''
  let clean = summary
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/\s+/g, ' ')
    .trim()
  const cleanTitle = (title || '').replace(/\s+/g, ' ').trim()
  if (!clean || clean === cleanTitle) return ''
  if (cleanTitle && clean.startsWith(cleanTitle)) {
    const remainder = clean.slice(cleanTitle.length).replace(/^[\s\-–—:：]+/, '').trim()
    return remainder.length >= 3 ? remainder : ''
  }
  return clean
}
</script>

<template>
  <div
    ref="viewport"
    class="relative min-h-0 flex-1 overflow-y-auto p-3.5 space-y-3.5"
    data-testid="article-list"
    @scroll="onScroll"
  >
    <!-- 加载骨架屏 -->
    <div
      v-if="loading && articles.length === 0"
      class="p-2 space-y-3.5"
    >
      <div v-for="i in 5" :key="i" class="p-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]/40 shadow-xs">
        <a-skeleton active :paragraph="{ rows: 2 }" :title="{ width: '65%' }" />
      </div>
    </div>

    <!-- 空状态 -->
    <div
      v-else-if="articles.length === 0"
      class="px-4 py-20 flex flex-col items-center justify-center text-center"
      data-testid="article-empty"
    >
      <div class="w-14 h-14 rounded-2xl bg-[color-mix(in_srgb,var(--primary-color)_10%,transparent)] text-[var(--primary-color)] flex items-center justify-center text-2xl mb-3 shadow-xs border border-[color-mix(in_srgb,var(--primary-color)_20%,transparent)]">
        <ReadOutlined />
      </div>
      <!-- 搜索无结果与「这个源就是空的」是两件事：
           前者要告诉用户去哪儿改条件，后者要引导去加订阅 -->
      <template v-if="feeds.searchQuery">
        <p class="text-sm font-bold text-[var(--text-primary)]">没有匹配的文章</p>
        <p class="text-xs text-[var(--text-muted)] mt-1">
          在标题、摘要与作者里都没找到「{{ feeds.searchQuery }}」
        </p>
        <button
          type="button"
          class="mt-3 px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] text-xs text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 cursor-pointer spring-transition"
          data-testid="empty-clear-search"
          @click="feeds.search('')"
        >
          清空搜索
        </button>
      </template>
      <template v-else>
        <p class="text-sm font-bold text-[var(--text-primary)]">这里还没有文章</p>
        <p class="text-xs text-[var(--text-muted)] mt-1">去「订阅」添加感兴趣的 RSS 订阅源试试</p>
      </template>
    </div>

    <!-- 自然流动文章卡片流 -->
    <template v-else>
      <article
        v-for="article in articles"
        :key="article.id"
        class="group relative w-full flex flex-col rounded-2xl px-3.5 py-3 border spring-transition cursor-pointer select-none"
        :class="[
          feeds.openArticleId === article.id && !ui.isMobile
            ? 'bg-[color-mix(in_srgb,var(--primary-color)_8%,var(--bg-surface-raised))] dark:bg-[color-mix(in_srgb,var(--primary-color)_14%,var(--bg-surface-raised))] border-[color-mix(in_srgb,var(--primary-color)_60%,transparent)] dark:border-[color-mix(in_srgb,var(--primary-color)_70%,transparent)] shadow-md ring-1 ring-[color-mix(in_srgb,var(--primary-color)_30%,transparent)]'
            : 'bg-[var(--bg-surface-raised)] border-[var(--border-subtle)] hover:border-[color-mix(in_srgb,var(--primary-color)_35%,var(--border-subtle))] hover:bg-[color-mix(in_srgb,var(--primary-color)_3%,var(--bg-surface-raised))] shadow-xs hover:shadow-md',
          isFaded(article)
            ? 'opacity-[0.55] hover:opacity-100'
            : '',
        ]"
        :data-testid="`article-row-${article.id}`"
        @click="emit('open', article)"
        @contextmenu="openMenu($event, article)"
        @mouseenter="onRowEnter(article)"
        @mouseleave="hoverEnd(article.id)"
      >
        <!-- 左侧 Accent 强调线：选中态常亮，未读态显现主色指示条 -->
        <div
          v-if="feeds.openArticleId === article.id && !ui.isMobile"
          class="absolute left-0 top-3 bottom-3 w-1 rounded-r-full bg-[var(--primary-color)]"
        />
        <div
          v-else-if="!article.is_read"
          class="absolute left-0 top-3 bottom-3 w-1 rounded-r-full bg-[var(--primary-color)] opacity-70"
        />

        <!-- 主体内容：图文水平排版（文本居左自适应填满，封面图居右） -->
        <div class="flex items-start justify-between min-w-0 gap-3">
          <!-- 文本区域：居左自适应填满 -->
          <div class="min-w-0 flex-1 flex flex-col">
            <!-- 顶部第一行：订阅源彩色胶囊 Badge + 未读状态 -->
            <div class="flex items-center gap-2 min-w-0 text-[11px] leading-tight">
              <!-- 订阅源来源胶囊 Badge（温润契合整体主题，单源视图下隐藏） -->
              <a-tooltip v-if="feeds.scope !== 'feed'" :title="getDisplayFeedTitle(article)">
                <span
                  class="font-semibold px-2.5 py-0.5 rounded-full truncate max-w-[160px] shrink-0 whitespace-nowrap text-[11px] leading-tight border transition-colors cursor-default bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border-[var(--border-subtle)] group-hover:border-[var(--primary-color)]/30 group-hover:text-[var(--primary-color)]"
                >
                  {{ getDisplayFeedTitle(article) }}
                </span>
              </a-tooltip>

              <!-- 未读圆润主色徽标点 -->
              <a-tooltip v-if="!article.is_read" title="未读">
                <span
                  class="size-1.5 shrink-0 rounded-full bg-[var(--primary-color)] ring-2 ring-[color-mix(in_srgb,var(--primary-color)_25%,transparent)]"
                  data-testid="unread-dot"
                  aria-label="未读"
                />
              </a-tooltip>
            </div>

            <!-- 文章标题：无论是否选中/已读均保持加粗厚重，hover 展示全称 -->
            <a-tooltip :title="getDisplayTitle(article)" placement="topLeft">
              <h3
                class="mt-1.5 line-clamp-2 break-words text-[14px] leading-snug font-bold transition-colors cursor-pointer"
                :class="[
                  feeds.openArticleId === article.id && !ui.isMobile
                    ? 'text-[var(--primary-color)]'
                    : article.is_read
                      ? 'text-slate-600 dark:text-slate-400 group-hover:text-slate-900 dark:group-hover:text-slate-100'
                      : 'text-slate-900 dark:text-slate-50',
                ]"
              >
                <template v-for="(seg, i) in titleSegments(article)" :key="i">
                  <mark v-if="seg.match" class="rounded-sm bg-amber-200/70 px-0.5 text-inherit dark:bg-amber-400/30">{{ seg.text }}</mark>
                  <template v-else>{{ seg.text }}</template>
                </template>
              </h3>
            </a-tooltip>

            <!-- 摘要：净化过滤重复，最多 2 行柔和呈现，无摘要时不占位 -->
            <p
              v-if="cleanSummary(article.title, article.summary)"
              class="mt-1 line-clamp-2 text-xs leading-relaxed text-slate-500 dark:text-slate-400"
            >
              <template v-for="(seg, i) in summarySegments(article)" :key="i">
                <mark v-if="seg.match" class="rounded-sm bg-amber-200/70 px-0.5 text-inherit dark:bg-amber-400/30">{{ seg.text }}</mark>
                <template v-else>{{ seg.text }}</template>
              </template>
            </p>

            <!-- 标签行：抽取出的主题词，点一下即按标签筛。最多三枚，
                 再多对分诊没帮助，只是把卡片撑高 -->
            <div
              v-if="visibleTags(article).length > 0"
              class="mt-1.5 flex flex-wrap items-center gap-1"
              data-testid="article-tags"
            >
              <button
                v-for="name in visibleTags(article)"
                :key="name"
                type="button"
                class="shrink-0 max-w-[110px] truncate rounded px-1.5 py-0.5 text-[10px] leading-tight transition-colors cursor-pointer"
                :class="
                  feeds.tag === name
                    ? 'bg-[color-mix(in_srgb,var(--primary-color)_16%,transparent)] text-[var(--primary-color)] font-semibold'
                    : 'bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[color-mix(in_srgb,var(--primary-color)_10%,transparent)]'
                "
                :title="`按标签「${name}」筛选`"
                :data-testid="`article-tag-${name}`"
                @click.stop="pickTag(name)"
              >
                {{ name }}
              </button>
              <span
                v-if="(article.tags?.length ?? 0) > MAX_TAGS"
                class="shrink-0 px-0.5 text-[10px] leading-tight text-[var(--text-muted)]"
                :title="(article.tags ?? []).slice(MAX_TAGS).join('、')"
              >
                +{{ (article.tags?.length ?? 0) - MAX_TAGS }}
              </span>
            </div>
          </div>

          <!-- 右侧封面主图（当存在主图且未加载失败时） -->
          <div
            v-if="getArticleImage(article) && !failedImages.has(article.id)"
            class="size-18 sm:size-20 rounded-xl overflow-hidden shrink-0 ml-3 bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] shadow-2xs self-center sm:self-start mt-0.5"
            data-testid="article-cover"
          >
            <img
              :src="getArticleImage(article)!"
              :alt="article.title"
              loading="lazy"
              referrerpolicy="strict-origin-when-cross-origin"
              class="w-full h-full object-cover transition-transform duration-300 group-hover:scale-105"
              @error="handleImageError(article.id)"
            />
          </div>
        </div>

        <!-- 独立元信息与操作行：紧凑高度优化，空间利用率极大提升 -->
        <div class="mt-2 pt-1.5 border-t border-[var(--border-subtle)]/60 flex items-center justify-between text-xs text-[var(--text-muted)] min-w-0">
          <!-- 左侧：发布时间与作者 -->
          <div class="flex items-center gap-1.5 min-w-0 text-[11px] truncate leading-none">
            <span class="shrink-0 whitespace-nowrap">{{ timeLabel(article.published_at) }}</span>
            <template v-if="article.author">
              <span class="shrink-0 select-none opacity-40">·</span>
              <span class="truncate max-w-[120px]" :title="article.author">{{ article.author }}</span>
            </template>
            <span v-if="!article.is_read" class="shrink-0 text-[10px] text-[var(--primary-color)] font-medium ml-1">未读</span>
          </div>

          <!-- 右侧：收藏与稍后读操作行（轻巧平齐，无多余大药丸框） -->
          <div
            class="flex items-center gap-0.5 shrink-0 transition-opacity duration-150"
            :class="ui.isMobile ? 'opacity-100' : 'opacity-80 group-hover:opacity-100'"
            data-testid="article-actions"
            @click.stop
          >
            <a-tooltip :title="article.is_favorite ? '取消收藏' : '收藏'">
              <button
                type="button"
                class="grid size-5.5 place-items-center rounded-md text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
                :class="article.is_favorite ? 'text-amber-500' : 'text-[var(--text-muted)] hover:text-amber-500'"
                :aria-label="article.is_favorite ? '取消收藏' : '收藏'"
                @click.stop="feeds.toggleFavorite(article)"
              >
                <StarFilled v-if="article.is_favorite" />
                <StarOutlined v-else />
              </button>
            </a-tooltip>
            <a-tooltip :title="article.is_read_later ? '移出稍后读' : '稍后读'">
              <button
                type="button"
                class="grid size-5.5 place-items-center rounded-md text-xs transition-colors hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
                :class="article.is_read_later ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--primary-color)]'"
                :aria-label="article.is_read_later ? '移出稍后读' : '稍后读'"
                @click.stop="feeds.toggleReadLater(article)"
              >
                <ClockCircleFilled v-if="article.is_read_later" />
                <ClockCircleOutlined v-else />
              </button>
            </a-tooltip>
          </div>
        </div>
      </article>

      <div
        v-if="loadingMore"
        class="py-3 flex items-center justify-center gap-2 text-xs text-[var(--text-muted)]"
      >
        <LoadingOutlined class="text-[var(--primary-color)]" />
        <span>加载更多文章…</span>
      </div>
    </template>

    <!-- 右键菜单：用绝对定位自绘，不用 a-dropdown。
         a-dropdown 的触发区是整个卡片，会和卡片自身的 click 抢事件；
         这里只要 contextmenu 一个入口，自绘更可控。 -->
    <Teleport to="body">
      <div
        v-if="menu"
        ref="menuElement"
        class="fixed z-[100] w-52 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] py-1 shadow-xl"
        :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
        data-testid="article-context-menu"
        role="menu"
      >
        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
          data-testid="menu-toggle-read"
          @click="menuToggleRead()"
        >
          <CheckOutlined class="text-[11px]" />
          {{ menu.article.is_read ? '标为未读' : '标为已读' }}
        </button>
        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
          data-testid="menu-toggle-favorite"
          @click="menuToggleFavorite()"
        >
          <component :is="menu.article.is_favorite ? StarFilled : StarOutlined" class="text-[11px]" />
          {{ menu.article.is_favorite ? '取消收藏' : '收藏' }}
        </button>
        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
          data-testid="menu-toggle-read-later"
          @click="menuToggleReadLater()"
        >
          <component
            :is="menu.article.is_read_later ? ClockCircleFilled : ClockCircleOutlined"
            class="text-[11px]"
          />
          {{ menu.article.is_read_later ? '移出稍后读' : '稍后读' }}
        </button>

        <div class="my-1 border-t border-[var(--border-subtle)]/70" />

        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
          data-testid="menu-mark-below"
          @click="menuMarkBelow()"
        >
          <CheckOutlined class="text-[11px]" />
          此条及以下全读
        </button>
        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
          data-testid="menu-mark-above"
          @click="menuMarkAbove()"
        >
          <CheckOutlined class="text-[11px]" />
          此条及以上全读
        </button>

        <div class="my-1 border-t border-[var(--border-subtle)]/70" />

        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer"
          data-testid="menu-hide"
          @click="menuHide()"
        >
          <EyeInvisibleOutlined class="text-[11px]" />
          隐藏这篇文章
        </button>
        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-left text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          data-testid="menu-open-original"
          :disabled="!menu.article.url"
          @click="menuOpenOriginal()"
        >
          <ExportOutlined class="text-[11px]" />
          在浏览器中打开
        </button>
      </div>
    </Teleport>
  </div>
</template>
