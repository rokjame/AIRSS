<script setup lang="ts">
/**
 * 深度精选 / 结构化要点速览卡片 (HomeDigestCard)。
 * 告别死板原始数据展示，采用结构化 TL;DR 论点提炼呈现，
 * 帮助读者在 10 秒内迅速吸纳文章精髓与核心论点。
 */
import { computed, ref } from 'vue'
import {
  StarOutlined,
  StarFilled,
  ClockCircleOutlined,
  ClockCircleFilled,
} from '@ant-design/icons-vue'
import { Tooltip as ATooltip } from 'ant-design-vue'

import type { Article } from '@/api'
import { convertText } from '@/utils/chinese'
import { useSettingsStore } from '@/stores/settings'
import { useFeedStore } from '@/stores/feed'

const props = defineProps<{
  article: Article
}>()

const emit = defineEmits<{
  (e: 'selectArticle', articleId: number): void
}>()

const settings = useSettingsStore()
const feeds = useFeedStore()
const imageFailed = ref(false)

const displayTitle = computed(() => {
  return convertText(props.article.title, settings.chineseVariant)
})

const displayFeedTitle = computed(() => {
  return convertText(props.article.feed_title || '订阅源', settings.chineseVariant)
})

/**
 * 结构化智能要点提炼 (TL;DR Points):
 * 将冗长的 RSS 原始摘要解析并提炼为 1~3 条核心要点与论据。
 */
const keyPoints = computed<string[]>(() => {
  if (!props.article.summary) return []

  const clean = props.article.summary
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/Matrix\s*首页推荐[，,\s]*/gi, '')
    .replace(/(?:查看全文|阅读全文|展开全文|Read\s*more|Continue\s*reading)[.…]*/gi, '')
    .replace(/\s+/g, ' ')
    .trim()

  if (!clean) return []

  // 按句号、分号或换行分句
  const sentences = clean
    .split(/[。；\n!?！？]/)
    .map((s) => s.trim())
    .filter((s) => s.length >= 10 && !s.startsWith('http'))

  if (sentences.length <= 1) {
    return [convertText(clean.slice(0, 140) + (clean.length > 140 ? '…' : ''), settings.chineseVariant)]
  }

  // 提取前 2~3 句高信息量论点
  return sentences.slice(0, 3).map((s) => convertText(s, settings.chineseVariant))
})

// 粗略预估阅读时长（按中文 400 字/分）
const readTimeMin = computed(() => {
  const len = (props.article.summary || '').length
  return Math.max(1, Math.min(15, Math.ceil(len / 120)))
})

function formatRelativeTime(dateStr: string): string {
  try {
    const time = new Date(dateStr).getTime()
    const diffHours = Math.round((Date.now() - time) / (1000 * 3600))
    if (diffHours <= 1) return '刚刚'
    if (diffHours < 24) return `${diffHours}小时前`
    const days = Math.round(diffHours / 24)
    return `${days}天前`
  } catch {
    return '近期'
  }
}
</script>

<template>
  <div
    class="group relative flex flex-col justify-between rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4 sm:p-5 shadow-xs hover:shadow-md transition-all duration-300 hover:border-[var(--primary-color)]/30 hover:-translate-y-0.5 cursor-pointer"
    data-testid="home-digest-card"
    @click="emit('selectArticle', article.id)"
  >
    <!-- 卡片主体内容 -->
    <div>
      <!-- 封面图（若存在且未加载失败） -->
      <div
        v-if="article.image_url && !imageFailed"
        class="w-full h-36 sm:h-40 rounded-xl overflow-hidden mb-3 bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]"
      >
        <img
          :src="article.image_url"
          :alt="article.title"
          loading="lazy"
          referrerpolicy="strict-origin-when-cross-origin"
          class="w-full h-full object-cover transition-transform duration-500 group-hover:scale-105"
          @error="imageFailed = true"
        />
      </div>

      <!-- 顶栏信源胶囊与发布时间 -->
      <div class="flex items-center justify-between gap-2 text-xs mb-2">
        <span
          class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium border truncate max-w-[160px] shrink-0 whitespace-nowrap bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border-[var(--border-subtle)] group-hover:border-[var(--primary-color)]/30 group-hover:text-[var(--primary-color)] transition-colors"
        >
          <span class="size-1.5 rounded-full bg-[var(--primary-color)]/70 shrink-0" />
          <span class="truncate">{{ displayFeedTitle }}</span>
        </span>

        <span class="text-[11px] text-[var(--text-muted)] shrink-0 whitespace-nowrap">
          {{ formatRelativeTime(article.published_at) }}
        </span>
      </div>

      <!-- 文章标题 -->
      <h4
        class="text-[14px] sm:text-[15px] font-bold leading-snug text-[var(--text-primary)] group-hover:text-[var(--primary-color)] transition-colors line-clamp-2"
        :title="displayTitle"
      >
        {{ displayTitle }}
      </h4>

      <!-- 结构化核心要点提炼 (TL;DR) -->
      <div v-if="keyPoints.length > 0" class="mt-2.5 space-y-1.5">
        <div
          v-for="(pt, idx) in keyPoints"
          :key="idx"
          class="flex items-start gap-1.5 text-xs text-[var(--text-secondary)] leading-relaxed"
        >
          <span class="size-1.5 rounded-full bg-[var(--primary-color)]/70 shrink-0 mt-1.5" />
          <span class="line-clamp-2">{{ pt }}</span>
        </div>
      </div>
    </div>

    <!-- 底部操作与元数据栏 -->
    <div class="mt-4 pt-3 border-t border-[var(--border-subtle)]/70 flex items-center justify-between text-xs text-[var(--text-muted)]">
      <!-- 作者与时长 -->
      <div class="flex items-center gap-1.5 text-[11px] min-w-0">
        <span v-if="article.author" class="truncate max-w-[90px] text-[var(--text-secondary)]">
          {{ article.author }}
        </span>
        <span v-if="article.author" class="opacity-40">·</span>
        <span>约 {{ readTimeMin }} 分钟</span>
      </div>

      <!-- 快捷操作按钮组 -->
      <div class="flex items-center gap-1 shrink-0" @click.stop>
        <a-tooltip :title="article.is_favorite ? '取消收藏' : '收藏'">
          <button
            type="button"
            class="grid size-6 place-items-center rounded-lg hover:bg-[var(--bg-surface-sunken)] transition-colors cursor-pointer"
            :class="article.is_favorite ? 'text-amber-500' : 'text-[var(--text-muted)] hover:text-amber-500'"
            @click.stop="feeds.toggleFavorite(article)"
          >
            <StarFilled v-if="article.is_favorite" />
            <StarOutlined v-else />
          </button>
        </a-tooltip>

        <a-tooltip :title="article.is_read_later ? '移出稍后读' : '稍后读'">
          <button
            type="button"
            class="grid size-6 place-items-center rounded-lg hover:bg-[var(--bg-surface-sunken)] transition-colors cursor-pointer"
            :class="article.is_read_later ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] hover:text-[var(--primary-color)]'"
            @click.stop="feeds.toggleReadLater(article)"
          >
            <ClockCircleFilled v-if="article.is_read_later" />
            <ClockCircleOutlined v-else />
          </button>
        </a-tooltip>
      </div>
    </div>
  </div>
</template>
