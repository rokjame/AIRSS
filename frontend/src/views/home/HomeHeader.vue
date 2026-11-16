<script setup lang="ts">
/**
 * 智能聚合主页顶部控制台。
 * 高度严格统一为全站基准线 h-14 (56px)，与左右两栏顶栏底部分割线水平绝对对齐。
 */
import { computed } from 'vue'
import { ReloadOutlined } from '@ant-design/icons-vue'

import AssistantSparkArt from '@/components/illustrations/AssistantSparkArt.vue'

export type TimeRange = '24h' | '3d' | '7d' | 'all'

const props = defineProps<{
  activeRange: TimeRange
  eventCount: number
  articleCount: number
  loading: boolean
}>()

const emit = defineEmits<{
  (e: 'update:activeRange', val: TimeRange): void
  (e: 'refresh'): void
}>()

const ranges: { key: TimeRange; label: string }[] = [
  { key: '24h', label: '今日 24h' },
  { key: '3d', label: '最近 3 天' },
  { key: '7d', label: '最近 7 天' },
  { key: 'all', label: '全部时间' },
]

const todayDateString = computed(() => {
  const d = new Date()
  const weekdays = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六']
  return `${d.getMonth() + 1}月${d.getDate()}日 · ${weekdays[d.getDay()]}`
})
</script>

<template>
  <header class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-4 sm:px-6 bg-[var(--bg-surface-raised)]/95 backdrop-blur-md glass-header sticky top-0 z-20">
    <!-- 左侧：主页标识、单行标题与日期徽标 -->
    <div class="flex items-center gap-2.5 min-w-0">
      <div class="size-7 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center shrink-0 border border-[var(--primary-color)]/20 shadow-xs">
        <AssistantSparkArt :size="16" />
      </div>

      <div class="flex items-center gap-2 min-w-0">
        <h1 class="text-sm sm:text-base font-bold text-[var(--text-primary)] tracking-tight truncate leading-none">
          今日脉络与智能简报
        </h1>
        <span class="hidden md:inline-block text-[11px] px-2 py-0.5 rounded-full bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)] shrink-0 whitespace-nowrap leading-tight">
          {{ todayDateString }}
        </span>
      </div>
    </div>

    <!-- 右侧：时间段切换器与操作按钮组（平齐高度 h-8） -->
    <div class="flex items-center gap-2 shrink-0">
      <!-- 时间段切换胶囊 -->
      <div class="flex items-center gap-0.5 p-0.5 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] text-xs">
        <button
          v-for="r in ranges"
          :key="r.key"
          type="button"
          class="px-2.5 py-1 rounded-lg font-semibold spring-transition cursor-pointer text-xs whitespace-nowrap"
          :class="
            activeRange === r.key
              ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          "
          :data-testid="`range-${r.key}`"
          @click="emit('update:activeRange', r.key)"
        >
          {{ r.label }}
        </button>
      </div>

      <!-- 刷新按钮 -->
      <button
        type="button"
        class="flex items-center gap-1.5 h-8 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:bg-[var(--bg-surface-raised)] text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--primary-color)]/30 active:scale-95 spring-transition cursor-pointer shadow-2xs whitespace-nowrap"
        :disabled="loading"
        data-testid="home-refresh"
        @click="emit('refresh')"
      >
        <ReloadOutlined :class="{ 'animate-spin': loading }" class="text-xs" />
        <span>刷新</span>
      </button>
    </div>
  </header>
</template>
