<script setup lang="ts">
/**
 * 焦点事件跨源聚合卡片。
 * 将多家订阅源报道同一突发事件的文章聚类成一张卡片，
 * 展示核心事实、信源对比，消除重复流水账。
 */
import { computed, ref } from 'vue'
import {
  DownOutlined,
  UpOutlined,
  RightOutlined,
} from '@ant-design/icons-vue'

import type { EventGroup, EventArticle } from '@/api'
import AssistantSparkArt from '@/components/illustrations/AssistantSparkArt.vue'
import { convertText } from '@/utils/chinese'
import { useSettingsStore } from '@/stores/settings'

const props = defineProps<{
  group: EventGroup
}>()

const emit = defineEmits<{
  (e: 'selectArticle', articleId: number): void
}>()

const settings = useSettingsStore()
const isExpanded = ref(false)

const primaryArticle = computed<EventArticle | undefined>(() => {
  return props.group.articles[0]
})

const displayTitle = computed(() => {
  if (!primaryArticle.value) return ''
  return convertText(primaryArticle.value.title, settings.chineseVariant)
})

const sourceCount = computed(() => props.group.articles.length)

// 去重后的来源列表
const uniqueSources = computed(() => {
  const map = new Map<number, string>()
  for (const art of props.group.articles) {
    if (!map.has(art.feed_id)) {
      map.set(art.feed_id, convertText(art.feed_title, settings.chineseVariant))
    }
  }
  return Array.from(map.entries()).map(([feedId, title]) => ({ feedId, title }))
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
    class="group relative flex flex-col rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4 sm:p-5 shadow-xs hover:shadow-md transition-all duration-300 hover:border-[var(--primary-color)]/30 hover:-translate-y-0.5"
    data-testid="home-event-card"
  >
    <!-- 顶部聚合指示徽标 -->
    <div class="flex items-center justify-between gap-2 text-xs text-[var(--text-muted)] mb-3">
      <div class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-bold text-[11px] border border-[var(--primary-color)]/20">
        <AssistantSparkArt :size="14" />
        <span>多源热点聚类 · {{ sourceCount }} 家信源</span>
      </div>

      <span v-if="primaryArticle" class="text-[11px] text-[var(--text-muted)]">
        {{ formatRelativeTime(primaryArticle.published_at) }}
      </span>
    </div>

    <!-- 焦点标题 -->
    <h3
      class="text-[15px] sm:text-[16px] font-bold leading-snug text-[var(--text-primary)] hover:text-[var(--primary-color)] transition-colors cursor-pointer line-clamp-2"
      :title="displayTitle"
      @click="primaryArticle && emit('selectArticle', primaryArticle.article_id)"
    >
      {{ displayTitle }}
    </h3>

    <!-- 多源信源列表胶囊 -->
    <div class="mt-3 flex flex-wrap items-center gap-1.5">
      <span class="text-[11px] text-[var(--text-muted)] shrink-0">交叉报道:</span>
      <span
        v-for="source in uniqueSources"
        :key="source.feedId"
        class="inline-block px-2 py-0.5 rounded-md text-[10px] font-medium bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)] shrink-0 whitespace-nowrap"
      >
        {{ source.title }}
      </span>
    </div>

    <!-- 底部操作与折叠对比栏 -->
    <div class="mt-4 pt-3 border-t border-[var(--border-subtle)]/70 flex items-center justify-between text-xs">
      <button
        type="button"
        class="inline-flex items-center gap-1 text-[var(--primary-color)] font-semibold hover:opacity-80 spring-transition cursor-pointer"
        @click="isExpanded = !isExpanded"
      >
        <span>{{ isExpanded ? '收起各方措辞' : '展开多源对比' }}</span>
        <component :is="isExpanded ? UpOutlined : DownOutlined" class="text-[10px]" />
      </button>

      <button
        v-if="primaryArticle"
        type="button"
        class="inline-flex items-center gap-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
        @click="emit('selectArticle', primaryArticle.article_id)"
      >
        <span>串读原委</span>
        <RightOutlined class="text-[10px]" />
      </button>
    </div>

    <!-- 展开的多源详细列表 -->
    <div
      v-if="isExpanded"
      class="mt-3 pt-2 space-y-2 border-t border-dashed border-[var(--border-subtle)] text-xs animate-in fade-in duration-200"
    >
      <div
        v-for="(art, idx) in group.articles"
        :key="art.article_id"
        class="p-2 rounded-xl bg-[var(--bg-surface-sunken)] hover:bg-[var(--primary-color)]/5 border border-transparent hover:border-[var(--primary-color)]/20 transition-all cursor-pointer flex items-start justify-between gap-2"
        @click="emit('selectArticle', art.article_id)"
      >
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-1.5 text-[10px] text-[var(--text-muted)] mb-0.5">
            <span class="font-bold text-[var(--primary-color)]">{{ idx + 1 }}.</span>
            <span class="font-semibold text-[var(--text-secondary)]">{{ convertText(art.feed_title, settings.chineseVariant) }}</span>
            <span>·</span>
            <span>{{ formatRelativeTime(art.published_at) }}</span>
          </div>
          <p class="font-medium text-[var(--text-primary)] text-xs line-clamp-1 hover:text-[var(--primary-color)]">
            {{ convertText(art.title, settings.chineseVariant) }}
          </p>
        </div>
        <RightOutlined class="text-[10px] text-[var(--text-muted)] shrink-0 mt-1" />
      </div>
    </div>
  </div>
</template>
