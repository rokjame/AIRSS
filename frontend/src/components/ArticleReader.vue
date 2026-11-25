<script setup lang="ts">
/**
 * 现代沉浸式正文阅读器。
 *
 * 结合用户设置中心的排版参数（字号、行距、栏宽、字体家族），
 * 提供舒适无干扰的长文阅读体验，支持交互式图片灯箱与引用跳转闪烁定位。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Tooltip as ATooltip } from 'ant-design-vue'
import {
  LinkOutlined,
  CloseOutlined,
  CalendarOutlined,
  UserOutlined,
  ThunderboltOutlined,
  LoadingOutlined,
  ReadOutlined,
} from '@ant-design/icons-vue'

import type { Article, ArticleContent } from '@/api'
import { useAssistantStore } from '@/stores/assistant'
import { useFeedStore } from '@/stores/feed'
import { useSettingsStore } from '@/stores/settings'
import { convertHtml, convertText } from '@/utils/chinese'
import { collapseBlankPosters } from '@/utils/blankPoster'
import { isLikelyExcerpt } from '@/utils/content'
import { observeBoldExemptions, syncBoldExemptions } from '@/utils/fontRender'
import { mediaCacheEnabled, proxyImagesInHtml } from '@/utils/mediaProxy'
import { resolveViewMode } from '@/utils/viewMode'
const props = defineProps<{
  article: Article
  content: ArticleContent | null
  loading?: boolean
  fetchingFullContent?: boolean
}>()

const emit = defineEmits<{
  fetchFullContent: []
  repairImages: []
}>()

const assistant = useAssistantStore()
const feeds = useFeedStore()
const settings = useSettingsStore()

const lightbox = ref<string | null>(null)
const bodyEl = ref<HTMLElement | null>(null)
// 图片代理开关在服务端，启动时问一次即可；关闭时正文原样直连源站
const mediaProxyEnabled = ref(false)
void mediaCacheEnabled().then((enabled) => {
  mediaProxyEnabled.value = enabled
})

const BLOCK_SELECTOR = 'p, li, blockquote, h2, h3, h4, td, pre'
const FLASH_CLASS = 'citation-flash'
const FLASH_MS = 2400
let flashTimer: number | null = null

const displayTitle = computed(() => convertText(props.article.title, settings.chineseVariant))
const displayFeedTitle = computed(() => convertText(props.article.feed_title, settings.chineseVariant))
const displayAuthor = computed(() => convertText(props.article.author, settings.chineseVariant))
const displaySummary = computed(() => convertText(props.article.summary, settings.chineseVariant))
const html = computed(() => {
  const converted = convertHtml(props.content?.html ?? '', settings.chineseVariant)
  if (!mediaProxyEnabled.value || !converted) return converted
  // 代理改写放在最后一步：中文转换会重写部分文本节点，但不动属性，
  // 两者顺序反过来也能工作，只是没必要让代理地址过一遍转换器。
  return proxyImagesInHtml(converted, props.article.url ?? undefined)
})
const isOfflineError = computed(() => props.content?.error?.includes('网络') ?? false)
const isExcerpt = computed(() => isLikelyExcerpt(props.content, props.article))

/** 原网页模式：整页快照塞进 iframe，保留原站排版与配图。 */
const webpageSrc = computed(() => {
  const url = props.article.url
  if (!url) return ''
  return `/api/webpage/proxy?url=${encodeURIComponent(url)}`
})
// 订阅可以给单个源指定打开方式，空串时才回落到全局设置
const effectiveViewMode = computed(() =>
  resolveViewMode(feeds.subscriptions, props.article.feed_id, settings.readerViewMode),
)
const showWebpage = computed(
  () => effectiveViewMode.value === 'webpage' && Boolean(webpageSrc.value) && !props.loading,
)

watch(
  () => assistant.highlight,
  (next) => {
    if (next) locate(next.text)
  },
)

// 正文渲染后收一遍纯色封面。
// 要盯三个信号，缺一个都会漏：
//   html      —— 换文章时 div 复用，节点不变但内容重绘
//   loading   —— 骨架屏撤掉的那一刻正文才出现
//   bodyEl    —— 正文已经在手上时组件才挂载，前两个都不会再变，
//                只有这个 null → 元素 的变化能通知到
// 不用 onMounted：它跑在骨架屏那一支还占着位置的时候，bodyEl 是 null。
// flush: 'post' 让回调落在 DOM 更新之后，拿得到真实的节点。
async function collapseCovers(): Promise<void> {
  const root = bodyEl.value
  if (root) await collapseBlankPosters(root)
}

watch([html, () => props.loading, bodyEl], collapseCovers, { flush: 'post' })

function locate(text: string): void {
  const root = bodyEl.value
  const converted = convertText(text, settings.chineseVariant)
  const needle = converted.replace(/\s+/g, ' ').trim()
  if (!root || !needle) return

  const blocks = Array.from(root.querySelectorAll<HTMLElement>(BLOCK_SELECTOR))
  let hit: HTMLElement | null = null
  for (const size of [needle.length, 40, 20, 12]) {
    if (size > needle.length) continue
    const probe = needle.slice(0, size)
    hit = blocks.find((block) => normalize(block.textContent ?? '').includes(probe)) ?? null
    if (hit) break
  }
  if (!hit) return

  hit.scrollIntoView({ block: 'center', behavior: 'smooth' })
  hit.classList.remove(FLASH_CLASS)
  void hit.offsetWidth
  hit.classList.add(FLASH_CLASS)
  if (flashTimer != null) window.clearTimeout(flashTimer)
  flashTimer = window.setTimeout(() => {
    hit?.classList.remove(FLASH_CLASS)
    flashTimer = null
  }, FLASH_MS)
}

function normalize(value: string): string {
  return value.replace(/\s+/g, ' ').trim()
}

onBeforeUnmount(() => {
  if (flashTimer != null) window.clearTimeout(flashTimer)
  stopBoldObserver?.()
  stopBoldObserver = null
})

// Telegram 的图片地址是限时签名，过期后一律 404。地址本身救不回来（token 是
// 不透明加密串，改不出有效期），唯一办法是回原帖重新解析一次正文——重抓
// 拿到的 <img src> 是新签发的，实测 404 → 200。
//
// 只在图片真的加载失败时才动手，且每篇文章只试一次：正文正常时不产生任何
// 额外请求，失败重试也不会因为反复触发而把原站打出流量。限定 telesco 域名
// 是因为别的站点破图原因五花八门（防盗链、下线），重抓正文帮不上忙。
const TELESCO_HOST = /(^|\.)telesco\.pe$/
let repairedArticleId: number | null = null

/** 取出这张图真正的源站地址——开启图片缓存时 src 是本站的代理地址。 */
function sourceOf(src: string): string {
  try {
    const url = new URL(src, window.location.href)
    if (url.pathname === '/api/media/proxy') return url.searchParams.get('url') || ''
  } catch {
    return ''
  }
  return src
}

function onImageError(event: Event): void {
  const target = event.target as HTMLElement | null
  if (!target || target.tagName !== 'IMG') return
  const source = sourceOf(target.getAttribute('src') || '')
  if (!source) return
  let host = ''
  try {
    host = new URL(source, window.location.href).hostname
  } catch {
    return
  }
  if (!TELESCO_HOST.test(host)) return
  if (repairedArticleId === props.article.id) return
  repairedArticleId = props.article.id
  emit('repairImages')
}

// error 事件不冒泡，必须在捕获阶段挂在容器上；v-html 插入的 <img> 不归 Vue
// 管，也只能这样拿到失败信号。
function watchImageErrors(el: HTMLElement | null): void {
  el?.addEventListener('error', onImageError, true)
}

let stopBoldObserver: (() => void) | null = null

watch(
  bodyEl,
  (el, prev) => {
    prev?.removeEventListener('error', onImageError, true)
    watchImageErrors(el)
    stopBoldObserver?.()
    stopBoldObserver = el ? observeBoldExemptions(el) : null
  },
  { flush: 'post' },
)

watch(
  [html, () => settings.fontWeight, () => settings.fontFamily, () => settings.customFont],
  () => {
    syncBoldExemptions(bodyEl.value)
  },
  { flush: 'post' },
)

// 换文章时允许再尝试一次
watch(
  () => props.article.id,
  () => {
    repairedArticleId = null
  },
)

function onContentClick(event: MouseEvent): void {
  const target = event.target as HTMLElement
  if (target.tagName === 'IMG') {
    const src = target.getAttribute('src')
    if (src) lightbox.value = src
    return
  }
  if (target.tagName === 'A') {
    const href = target.getAttribute('href')
    const linkText = (target.textContent || '').trim()
    // 当正文仍为 RSS 截断摘要且用户点击正文中的「查看全文/阅读全文」外链时，
    // 优先在当前阅读器内直接触发全文提取，彻底免除跳转外部浏览器网页的打断体验。
    if (
      isExcerpt.value &&
      props.content?.source !== 'fetch' &&
      /(?:查看全文|阅读全文|阅读更多|展开全文|继续阅读|Read\s*more|Continue\s*reading)/i.test(linkText)
    ) {
      event.preventDefault()
      emit('fetchFullContent')
      return
    }
    if (href && !href.startsWith('#')) {
      event.preventDefault()
      window.open(href, '_blank', 'noopener,noreferrer')
    }
  }
}
</script>

<template>
  <!-- 原网页模式：整页快照直接铺满，不再套本站排版（原站有自己的版式） -->
  <div v-if="showWebpage" class="h-full w-full" data-testid="article-webpage">
    <iframe
      :src="webpageSrc"
      class="h-full min-h-[75vh] w-full border-0 bg-white"
      sandbox="allow-same-origin"
      referrerpolicy="no-referrer"
      title="原网页视图"
    />
  </div>

  <article
    v-else
    class="mx-auto w-full px-6 py-10"
    :style="{
      maxWidth: 'var(--reading-measure, 68ch)',
      fontFamily: 'var(--reading-font-family, inherit)',
    }"
  >
    <!-- 文章头部 -->
    <header class="mb-10">
      <div class="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-[var(--text-muted)] mb-5">
        <span class="rounded-full bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] px-2.5 py-0.5 font-semibold text-xs border border-[color-mix(in_srgb,var(--primary-color)_24%,transparent)]">
          {{ displayFeedTitle }}
        </span>
        <template v-if="displayAuthor && displayAuthor !== displayFeedTitle && !displayFeedTitle.includes(displayAuthor)">
          <span aria-hidden="true" class="text-[var(--border-subtle)]">·</span>
          <span class="flex items-center gap-1 font-medium text-[var(--text-secondary)]">
            <UserOutlined />
            {{ displayAuthor }}
          </span>
        </template>
        <span aria-hidden="true" class="text-[var(--border-subtle)]">·</span>
        <span class="flex items-center gap-1 font-medium">
          <CalendarOutlined />
          {{ new Date(article.published_at).toLocaleString('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) }}
        </span>
      </div>

      <h1 class="text-3xl sm:text-4xl font-extrabold leading-tight tracking-tight text-[var(--text-primary)]" style="font-family: inherit">
        {{ displayTitle }}
      </h1>

      <div v-if="article.url" class="mt-5">
        <a
          :href="article.url"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center gap-1.5 text-xs text-[var(--primary-color)] hover:opacity-80 font-medium px-3 py-1.5 rounded-full bg-[var(--primary-color)]/10 border border-[var(--primary-color)]/20 shadow-xs spring-transition"
        >
          <span>访问原文网页</span>
          <LinkOutlined class="text-[10px]" />
        </a>
      </div>
    </header>

    <!-- 加载中：极淡的呼吸，不用强闪 animate-pulse -->
    <div v-if="loading" class="py-12 space-y-4" aria-label="正在加载正文">
      <div class="h-4 bg-[var(--bg-surface-sunken)] rounded ds-loading w-3/4" />
      <div class="h-4 bg-[var(--bg-surface-sunken)] rounded ds-loading w-full" />
      <div class="h-4 bg-[var(--bg-surface-sunken)] rounded ds-loading w-5/6" />
      <div class="h-4 bg-[var(--bg-surface-sunken)] rounded ds-loading w-2/3" />
    </div>

    <!-- 正文渲染 -->
    <template v-else-if="html">
      <div
        class="reading-body"
        data-testid="article-body"
        @click="onContentClick"
        v-html="html"
        ref="bodyEl"
      />

      <!-- RSS 简短摘要提示与一键提取全文卡片 -->
      <div
        v-if="isExcerpt && content?.source !== 'fetch' && article.url"
        class="my-8 rounded-2xl border border-[color-mix(in_srgb,var(--primary-color)_30%,var(--border-subtle))] bg-[color-mix(in_srgb,var(--primary-color)_6%,var(--bg-surface-raised))] p-5 shadow-xs"
        data-testid="full-content-prompt"
      >
        <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div class="flex items-start gap-3">
            <div class="size-8 rounded-xl bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] flex items-center justify-center shrink-0 text-sm mt-0.5">
              <ThunderboltOutlined />
            </div>
            <div>
              <h4 class="text-sm font-bold text-[var(--text-primary)]">当前为 RSS 摘要预览</h4>
              <p class="text-xs text-[var(--text-secondary)] mt-0.5 leading-relaxed">
                订阅源仅提供了简短摘要。无需跳转外部网页，可直接一键提取原网页图文正文进行沉浸式阅读。
              </p>
            </div>
          </div>
          <button
            type="button"
            class="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[var(--primary-color)] hover:bg-[var(--primary-color)]/90 px-4 py-2 text-xs font-semibold text-white shadow-sm active:scale-95 spring-transition cursor-pointer disabled:opacity-60"
            :disabled="fetchingFullContent"
            data-testid="fetch-full-btn-inline"
            @click="emit('fetchFullContent')"
          >
            <LoadingOutlined v-if="fetchingFullContent" class="animate-spin" />
            <ReadOutlined v-else />
            <span>{{ fetchingFullContent ? '正在提取全文…' : '提取原网页全文' }}</span>
          </button>
        </div>
        <p v-if="content?.error" class="mt-2.5 text-xs text-amber-600 dark:text-amber-400">
          提取提示：{{ content.error }}
        </p>
      </div>

      <!-- 全文提取来源与状态标记 -->
      <div
        v-else-if="content?.source === 'fetch'"
        class="mt-12 pt-6 border-t border-[var(--border-subtle)] flex items-center justify-between text-xs text-[var(--text-muted)]"
      >
        <span class="flex items-center gap-1.5">
          <span class="size-2 rounded-full bg-[var(--primary-color)] inline-block"></span>
          <span>已提取原网页完整正文</span>
        </span>
        <button
          type="button"
          class="text-[var(--primary-color)] hover:underline cursor-pointer flex items-center gap-1"
          :disabled="fetchingFullContent"
          @click="emit('fetchFullContent')"
        >
          <LoadingOutlined v-if="fetchingFullContent" class="animate-spin" />
          <span>{{ fetchingFullContent ? '重新抓取中…' : '重新抓取全文' }}</span>
        </button>
      </div>
    </template>

    <!-- 正文空状态/错误状态：平实的说明段落，不用浮空卡片 -->
    <div v-else class="py-6 text-sm">
      <p class="font-medium text-[var(--text-secondary)]">
        {{ isOfflineError ? '当前网络不可用，该文章正文暂未缓存。' : '正文暂不可用。' }}
      </p>
      <p v-if="content?.error" class="mt-1 text-xs text-[var(--text-muted)]">{{ content.error }}</p>
      <p v-if="displaySummary" class="mt-5 whitespace-pre-wrap text-sm leading-relaxed text-[var(--text-secondary)] border-t border-[var(--border-subtle)] pt-5">
        {{ displaySummary }}
      </p>
      <div v-if="article.url" class="mt-5">
        <button
          type="button"
          class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[var(--primary-color)] text-white text-xs font-semibold hover:opacity-95 active:scale-95 spring-transition cursor-pointer disabled:opacity-60"
          :disabled="fetchingFullContent"
          data-testid="fetch-full-btn-empty"
          @click="emit('fetchFullContent')"
        >
          <LoadingOutlined v-if="fetchingFullContent" class="animate-spin" />
          <ReadOutlined v-else />
          <span>{{ fetchingFullContent ? '正在抓取原网页正文…' : '尝试抓取原网页全文' }}</span>
        </button>
      </div>
    </div>

    <!-- 图片灯箱 (Lightbox) -->
    <transition name="fade">
      <div
        v-if="lightbox"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-6"
        @click="lightbox = null"
      >
        <a-tooltip title="关闭图片预览">
          <button
            class="absolute top-6 right-6 grid size-9 place-items-center rounded-lg bg-white/10 text-white hover:bg-white/20 transition-colors cursor-pointer"
            aria-label="关闭图片预览"
            @click="lightbox = null"
          >
            <CloseOutlined />
          </button>
        </a-tooltip>
        <img
          :src="lightbox"
          alt="Preview"
          referrerpolicy="strict-origin-when-cross-origin"
          class="max-h-[90vh] max-w-[90vw] object-contain rounded-lg"
        />
      </div>
    </transition>
  </article>
</template>

<style scoped>
.reading-body {
  font-size: var(--reading-font-size, 17px);
  line-height: var(--reading-leading, 1.7);
  font-weight: var(--reading-font-weight, 400);
  letter-spacing: var(--reading-letter-spacing, normal);
  /* 字体渲染（移植优化自脚本 416688）：
     - -webkit-text-stroke 保持 0px transparent，避免破坏 ClearType 字形对齐产生毛刺
     - text-shadow 由次阈值 currentcolor 微墨层与可选纸墨柔化构成，自动适配浅/深色背景 */
  -webkit-text-stroke: var(--reading-text-stroke, 0px transparent);
  text-shadow: var(--reading-active-shadow, none);
  -webkit-font-smoothing: var(--reading-smoothing, auto);
  -moz-osx-font-smoothing: var(--reading-moz-smoothing, auto);
  text-rendering: var(--reading-text-render, optimizeLegibility);
  font-kerning: var(--reading-font-kerning, auto);
  font-optical-sizing: var(--reading-font-optical, auto);
  color: var(--text-primary);
  overflow-wrap: break-word;
  text-wrap: pretty;
  /* 两端对齐跟随设置。放在容器上而不是 p 上：列表项、div 里的正文也一并对齐。 */
  text-align: var(--reading-align, left);
}

/* 粗体豁免增浓（静态选择器 + 动态扫描 `[data-fr-bold]`）：
   字重 ≥600 时字形本身已饱满，只保留可选柔化，不再叠加强化层。 */
.reading-body :deep(h1),
.reading-body :deep(h2),
.reading-body :deep(h3),
.reading-body :deep(h4),
.reading-body :deep(h5),
.reading-body :deep(h6),
.reading-body :deep(b),
.reading-body :deep(strong),
.reading-body :deep(th),
.reading-body :deep(dt),
.reading-body :deep(summary),
.reading-body :deep([data-fr-bold]),
.reading-body :deep([ultimate-bold-correct]) {
  font-synthesis: weight style;
  -webkit-text-stroke: var(--reading-no-stroke, 0px transparent);
  text-shadow: var(--reading-active-bold-shadow, none);
}

/* 代码块、数学公式与图标整族豁免（对应脚本 `fontCSS` 与 `fontEx` 排除规则）。 */
.reading-body :deep(pre),
.reading-body :deep(pre *),
.reading-body :deep(code),
.reading-body :deep(code *),
.reading-body :deep(kbd),
.reading-body :deep(samp) {
  text-shadow: none;
  -webkit-text-stroke: var(--reading-no-stroke, 0px transparent);
  font-feature-settings: "liga" 0, "tnum", "zero";
}

.reading-body :deep(math),
.reading-body :deep(math *),
.reading-body :deep(mjx-container),
.reading-body :deep(mjx-container *),
.reading-body :deep(.katex),
.reading-body :deep(.katex *),
.reading-body :deep([class*='icon' i]),
.reading-body :deep([class*='symbols' i]),
.reading-body :deep([class*='glyph']),
.reading-body :deep(i[class]),
.reading-body :deep(svg),
.reading-body :deep(svg *) {
  text-shadow: none;
  -webkit-text-stroke: var(--reading-no-stroke, 0px transparent);
}

/* 选中高亮时剥离文字阴影，防止选区背景与阴影叠加发虚（对应脚本 `selectionCss`） */
.reading-body ::selection,
.reading-body :deep(::selection) {
  text-shadow: none;
  -webkit-text-stroke: var(--reading-no-stroke, 0px transparent);
}

.reading-body :deep(p) {
  margin: 0 0 var(--reading-paragraph-spacing, 1.3em);
  text-indent: var(--reading-indent, 0);
}

/* 图注、引用、列表项里的段落不缩进：它们各自已经有缩进或居中，
   再叠一层首行缩进只会让第一行比后面短一截，看着像排坏了。 */
.reading-body :deep(figure p),
.reading-body :deep(blockquote p),
.reading-body :deep(li p),
.reading-body :deep(table p) {
  text-indent: 0;
}

.reading-body :deep(h2),
.reading-body :deep(h3),
.reading-body :deep(h4) {
  margin: 2.2em 0 0.7em;
  font-weight: 700;
  line-height: 1.35;
  color: var(--text-primary);
  /* 与小节标题同理不用 balance：中文标题没有空格，balance 会把能排满的行
     也提前截断，两三行都只剩一半宽。pretty 只处理末行孤字。 */
  text-wrap: pretty;
}

.reading-body :deep(h2) {
  font-size: 1.5em;
  padding-bottom: 0.3em;
  border-bottom: 1px solid var(--border-subtle);
}

.reading-body :deep(h3) {
  font-size: 1.2em;
}

/* 正文链接不再用「蓝 + 下划线」把全篇切碎（craft-floor）：
   同色 + 字重 + 只在 hover 时才出现细下划线，underline-offset 由全局 a 统一。 */
.reading-body :deep(a) {
  color: inherit;
  font-weight: 500;
  text-decoration: none;
  box-shadow: inset 0 -1px 0 color-mix(in srgb, var(--primary-color) 45%, transparent);
  transition: box-shadow var(--duration-fast) var(--ease-out),
    color var(--duration-fast) var(--ease-out);
}

.reading-body :deep(a:hover) {
  color: var(--primary-color);
  box-shadow: inset 0 -2px 0 var(--primary-color);
}

/* display: block 必须写：img 默认是 inline，`margin: auto` 在 inline 元素上
   算出来是 0，Telegram 那种 324px 的小图就会紧贴左边、右侧空出半个版面，
   看起来像"图没加载完"。块级化之后小图居中、大图撑满，两种情况都不留怪缝。 */
.reading-body :deep(img) {
  display: block;
  max-width: 100%;
  height: auto;
  border-radius: var(--radius-lg);
  cursor: zoom-in;
  margin: 1.5em auto;
}

/* 内嵌播放器：不给尺寸会塌成 150px 的默认高度，或按 iframe 内容高度撑成几千像素。
   16:9 的 aspect-ratio 让 BBC / YouTube / B 站这些横版播放器都落在一个合理高度。
   音频播放器自己带了 height（抽取时给的 80），交给它按内容高度显示——
   用属性选而不是另加类名，省得前端还要认识后端的约定。 */
.reading-body :deep(iframe:not([height])) {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 9;
  height: auto;
  margin: 1.6em auto;
  border: 0;
  border-radius: var(--radius-lg);
  background: var(--bg-surface-sunken);
}

.reading-body :deep(iframe[height]) {
  display: block;
  width: 100%;
  margin: 1.2em auto;
  border: 0;
  border-radius: var(--radius-lg);
  background: var(--bg-surface-sunken);
}

.reading-body :deep(video) {
  display: block;
  max-width: 100%;
  height: auto;
  margin: 1.6em auto;
  border-radius: var(--radius-lg);
  background: var(--bg-surface-sunken);
}

.reading-body :deep(audio) {
  display: block;
  width: 100%;
  margin: 1.2em 0;
}

/* 窄屏上 16:9 会让竖版视频显得太小，改成按内容比例 */
@media (max-width: 640px) {
  .reading-body :deep(iframe:not([height])) {
    aspect-ratio: 4 / 3;
  }
}

.reading-body :deep(pre) {
  margin: 1.4em 0;
  padding: 14px 16px;
  overflow-x: auto;
  border-radius: var(--radius-lg);
  background: var(--bg-surface-sunken);
  border: 1px solid var(--border-subtle);
  font-size: 0.88em;
  line-height: 1.6;
}

.reading-body :deep(pre code) {
  white-space: pre;
  font-family: var(--font-mono);
}

.reading-body :deep(:not(pre) > code) {
  padding: 0.2em 0.4em;
  border-radius: var(--radius-sm);
  background: var(--bg-surface-sunken);
  font-size: 0.88em;
  font-family: var(--font-mono);
}

/* 引用用缩进 + 字色表达，不用彩色 border-left（impeccable side-tab 命中项）。
   craft-floor：>1px 的有色侧边描边一律不用。 */
.reading-body :deep(blockquote) {
  margin: 1.6em 0;
  padding: 0.2em 0 0.2em 1.4em;
  border-left: 1px solid var(--border-subtle);
  color: var(--text-secondary);
  font-style: italic;
}

.reading-body :deep(ul),
.reading-body :deep(ol) {
  margin: 0 0 1.2em;
  padding-left: 1.5em;
}

.reading-body :deep(li) {
  margin: 0.35em 0;
}

.reading-body :deep(table) {
  display: block;
  max-width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
  margin: 1.5em 0;
}

.reading-body :deep(table th),
.reading-body :deep(table td) {
  border: 1px solid var(--border-subtle);
  padding: 8px 12px;
}

.reading-body :deep(table th) {
  background: var(--bg-surface-raised);
}

.reading-body :deep(figure) {
  margin: 1.5em 0;
}

.reading-body :deep(figcaption) {
  margin-top: 0.5em;
  font-size: 0.85em;
  color: var(--text-muted);
  text-align: center;
}

/* 图注。源站常把说明写成 figure 里的 <p>（BBC 是 figure > div > p，
   少数派是 figure 后面的 p.Copyright），白名单不做标签改写，
   于是它们和正文一个字号一个颜色，读起来像正文里插了一句无关的话。
   按位置认：figure 里的段落就是图注。 */
.reading-body :deep(figure p) {
  margin: 0.5em 0 0;
  font-size: 0.85em;
  line-height: 1.6;
  color: var(--text-muted);
}

/* 纯色封面折叠后剩下的那行文字链（见 utils/blankPoster）。它替代了一张
   占掉半屏的黑方块，所以不能再占版面：一行小字、跟图注同阶、悬停才提示可点。 */
.reading-body :deep(.cover-only) {
  margin: 1.25em 0;
}

.reading-body :deep(.cover-link) {
  display: inline-flex;
  align-items: baseline;
  gap: 0.4em;
  font-size: 0.85em;
  color: var(--text-muted);
  text-decoration: none;
  transition: color 0.16s var(--ease-out);
}

.reading-body :deep(.cover-link)::before {
  content: '▸';
}

.reading-body :deep(.cover-link:hover) {
  color: var(--primary-color);
  text-decoration: underline;
  text-underline-offset: 0.25em;
}

/* 引用跳转高亮：唯一被设计过的「应答」瞬间，指数 ease-out */
.reading-body :deep(.citation-flash) {
  animation: citation-flash 2.4s var(--ease-out);
  border-radius: var(--radius-sm);
}

@keyframes citation-flash {
  0%,
  35% {
    background-color: color-mix(in srgb, var(--primary-color) 25%, transparent);
  }
  100% {
    background-color: transparent;
  }
}

.fade-enter-active {
  transition: opacity var(--duration-normal) var(--ease-out);
}
.fade-leave-active {
  transition: opacity var(--duration-fast) var(--ease-out);
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
