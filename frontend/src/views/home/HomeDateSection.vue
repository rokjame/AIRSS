<script setup lang="ts">
/**
 * 按日期分割区块容器 (HomeDateSection)。
 * 承载单个日期的分割标题、今日智能速览简报 (Daily Briefing)
 * 以及按照领域分类展示的专栏内容流。
 */
import { CalendarOutlined } from '@ant-design/icons-vue'

import type { Article, EventGroup } from '@/api'
import HomeBriefingCard from './HomeBriefingCard.vue'
import HomeCategorySection from './HomeCategorySection.vue'

export interface CategoryGroupData {
  name: string
  articles: Article[]
  events: EventGroup[]
}

const props = defineProps<{
  dateKey: string
  dateLabel: string
  isToday: boolean
  articles: Article[]
  events: EventGroup[]
  categoryGroups: CategoryGroupData[]
  aiSummaryText?: string | undefined
  isGenerating?: boolean | undefined
  assistantEnabled?: boolean | undefined
}>()

const emit = defineEmits<{
  (e: 'selectArticle', articleId: number): void
  (e: 'generateSummary', dateKey: string): void
}>()
</script>

<template>
  <section class="space-y-6" data-testid="home-date-section">
    <!-- 日期分割横幅 (Date Divider Banner) -->
    <div class="flex flex-wrap items-center justify-between gap-3 pt-4 border-t-2 border-[var(--border-subtle)]/70">
      <div class="flex items-center gap-2.5">
        <div
          class="size-8 rounded-xl flex items-center justify-center text-sm shadow-2xs font-bold"
          :class="
            isToday
              ? 'bg-[var(--primary-color)] text-white'
              : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)]'
          "
        >
          <CalendarOutlined />
        </div>

        <div>
          <h2 class="text-base sm:text-lg font-bold tracking-tight text-[var(--text-primary)]">
            {{ dateLabel }}
          </h2>
        </div>

        <span
          v-if="isToday"
          class="text-[10px] px-2 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-bold border border-[var(--primary-color)]/20 whitespace-nowrap"
        >
          今日实时
        </span>
      </div>

      <!-- 本日数据统计徽标 -->
      <div class="text-xs text-[var(--text-muted)] flex items-center gap-2">
        <span class="px-2.5 py-1 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] font-medium whitespace-nowrap">
          共 <strong>{{ articles.length }}</strong> 篇资讯 · <strong>{{ categoryGroups.length }}</strong> 大领域 · <strong>{{ events.length }}</strong> 组热点
        </span>
      </div>
    </div>

    <!-- 本日专属智能简报卡片 (Executive Daily Briefing) -->
    <HomeBriefingCard
      :date-label="dateLabel"
      :article-count="articles.length"
      :events="events"
      :ai-summary-text="aiSummaryText"
      :is-generating="isGenerating"
      :assistant-enabled="assistantEnabled"
      @generate-summary="emit('generateSummary', dateKey)"
      @select-article="emit('selectArticle', $event)"
    />

    <!-- 按分类专题展示专栏流 (Categorized Sections) -->
    <div class="space-y-6 pl-0 sm:pl-2">
      <HomeCategorySection
        v-for="catGroup in categoryGroups"
        :key="catGroup.name"
        :category-name="catGroup.name"
        :articles="catGroup.articles"
        :events="catGroup.events"
        @select-article="emit('selectArticle', $event)"
      />
    </div>
  </section>
</template>
