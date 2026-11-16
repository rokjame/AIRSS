<script setup lang="ts">
/**
 * 分类专栏区块组件 (HomeCategorySection)。
 * 在每个日期内，将内容按专题领域进行归类与提炼展示。
 * 当单个分类文章较多时，自动采用横向弹性滚动轨道（Snap-Scroll Track），
 * 限制纵向占用空间，并通过左右控制按钮与横向滚动条平滑浏览。
 */
import { computed, ref } from 'vue'
import { FolderOutlined, FireOutlined, LeftOutlined, RightOutlined } from '@ant-design/icons-vue'

import type { Article, EventGroup } from '@/api'
import HomeEventCard from './HomeEventCard.vue'
import HomeDigestCard from './HomeDigestCard.vue'

const props = defineProps<{
  categoryName: string
  articles: Article[]
  events: EventGroup[]
}>()

const emit = defineEmits<{
  (e: 'selectArticle', articleId: number): void
}>()

const scrollTrack = ref<HTMLElement | null>(null)

// 超过 3 篇时进入横向滚动展示，避免大面积堆叠撑爆纵向视野
const isScrollable = computed(() => props.articles.length > 3)

function handleScroll(direction: 'left' | 'right'): void {
  if (!scrollTrack.value) return
  const offset = direction === 'left' ? -360 : 360
  scrollTrack.value.scrollBy({ left: offset, behavior: 'smooth' })
}

// 分类信息指示
const categoryHighlight = computed(() => {
  if (props.events.length > 0) {
    return `包含 ${props.events.length} 组多源交叉热点`
  }
  if (props.articles.length > 0) {
    return `共收录 ${props.articles.length} 篇精选资讯`
  }
  return ''
})
</script>

<template>
  <div class="space-y-3.5" data-testid="home-category-section">
    <!-- 分类头部条：包含分类名、条目徽章、右侧提示与横向滚动步进按钮 -->
    <div class="flex items-center justify-between gap-2 px-1">
      <div class="flex items-center gap-2 min-w-0">
        <div class="size-6 rounded-lg bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] flex items-center justify-center text-xs shrink-0">
          <FolderOutlined />
        </div>
        <h4 class="text-xs sm:text-sm font-bold tracking-tight text-[var(--text-primary)] truncate">
          {{ categoryName }}
        </h4>
        <span class="text-[10px] px-2 py-0.5 rounded-full bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)] font-semibold shrink-0">
          {{ articles.length + events.length }} 篇/组
        </span>
      </div>

      <div class="flex items-center gap-2 shrink-0">
        <div v-if="categoryHighlight" class="text-[11px] text-[var(--text-muted)] hidden sm:flex items-center gap-1">
          <FireOutlined v-if="events.length > 0" class="text-amber-500 text-xs" />
          <span class="truncate max-w-[220px]">{{ categoryHighlight }}</span>
        </div>

        <!-- 横向滚动控制微按钮组 (仅当条目超出时展示) -->
        <div v-if="isScrollable" class="flex items-center gap-1 bg-[var(--bg-surface-sunken)] p-0.5 rounded-lg border border-[var(--border-subtle)]">
          <button
            type="button"
            class="size-6 rounded flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-raised)] active:scale-90 spring-transition cursor-pointer"
            aria-label="向左滑动"
            title="向左滑动"
            @click="handleScroll('left')"
          >
            <LeftOutlined class="text-[10px]" />
          </button>
          <button
            type="button"
            class="size-6 rounded flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-raised)] active:scale-90 spring-transition cursor-pointer"
            aria-label="向右滑动"
            title="向右滑动"
            @click="handleScroll('right')"
          >
            <RightOutlined class="text-[10px]" />
          </button>
        </div>
      </div>
    </div>

    <!-- 属于该分类的多源聚类卡片 -->
    <div v-if="events.length > 0" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      <HomeEventCard
        v-for="(grp, idx) in events"
        :key="idx"
        :group="grp"
        @select-article="emit('selectArticle', $event)"
      />
    </div>

    <!-- 属于该分类的精选资讯提炼卡片流：超量时横向自适应吸附滚动，少量时标准单行网格 -->
    <div v-if="articles.length > 0">
      <!-- 模式 A：超过 3 篇，横向弹性滑动轨道（限制纵向占用，优雅横向滚动） -->
      <div
        v-if="isScrollable"
        ref="scrollTrack"
        class="flex gap-4 overflow-x-auto pb-3 pt-1 scroll-smooth snap-x snap-mandatory scrollbar-thin [scrollbar-gutter:stable]"
        data-testid="category-scroll-track"
      >
        <div
          v-for="art in articles"
          :key="art.id"
          class="w-[280px] sm:w-[320px] md:w-[340px] shrink-0 snap-start flex flex-col"
        >
          <HomeDigestCard
            :article="art"
            class="h-full"
            @select-article="emit('selectArticle', $event)"
          />
        </div>
      </div>

      <!-- 模式 B：<= 3 篇，单行标准网格布局 -->
      <div
        v-else
        class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4"
      >
        <HomeDigestCard
          v-for="art in articles"
          :key="art.id"
          :article="art"
          @select-article="emit('selectArticle', $event)"
        />
      </div>
    </div>
  </div>
</template>
