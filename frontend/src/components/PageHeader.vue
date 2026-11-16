<script setup lang="ts">
/**
 * 全站统一页面标题栏 (PageHeader)。
 * 排版为骨架：标题是主角，图标是线性的配角；无渐变方块、无 eyebrow、无 pill 泛滥。
 */
import { MenuOutlined } from '@ant-design/icons-vue'
import { Tooltip as ATooltip } from 'ant-design-vue'
import { useUiStore } from '@/stores/ui'

const props = withDefaults(
  defineProps<{
    title: string
    subtitle?: string
    icon?: any
    badge?: string | number | undefined
    badgeColor?: string
    showMobileMenu?: boolean
  }>(),
  {
    subtitle: '',
    icon: undefined,
    badge: undefined,
    badgeColor: 'blue',
    showMobileMenu: true,
  },
)

const ui = useUiStore()
</script>

<template>
  <header
    class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-4 sm:px-6 bg-[var(--bg-surface-raised)]/95 backdrop-blur-md glass-header z-10 sticky top-0"
  >
    <!-- 左侧：汉堡按钮 + 线性图标 + 标题层级 -->
    <div class="flex items-center gap-2.5 min-w-0">
      <!-- 移动端汉堡切换抽屉（桌面端折叠展开由侧栏自身统一控制，避免重复按钮并排） -->
      <a-tooltip v-if="ui.isMobile && showMobileMenu" title="打开侧边导航">
        <button
          class="flex size-8 shrink-0 items-center justify-center rounded-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] active:scale-95 spring-transition cursor-pointer"
          aria-label="打开侧边导航"
          data-testid="toggle-left"
          @click="ui.toggleLeft()"
        >
          <MenuOutlined class="text-sm" />
        </button>
      </a-tooltip>

      <!-- 现代圆角微光图标底盒：跟随当前主题主色调 -->
      <div
        v-if="props.icon"
        class="size-7 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs"
        :class="ui.isMobile && showMobileMenu ? 'hidden sm:flex' : ''"
      >
        <component :is="props.icon" />
      </div>

      <!-- 标题与副标题 -->
      <div class="min-w-0 flex items-center gap-2">
        <h1 class="truncate text-sm sm:text-base font-bold tracking-tight text-[var(--text-primary)]" style="font-family: var(--font-display)">
          {{ props.title }}
        </h1>
        <span
          v-if="props.badge !== undefined && props.badge !== ''"
          class="inline-flex items-center rounded-full px-2 py-0.2 text-[10px] font-semibold bg-[var(--primary-color)]/10 text-[var(--primary-color)] border border-[var(--primary-color)]/20 shrink-0 leading-tight"
        >
          {{ props.badge }}
        </span>
        <span
          v-if="props.subtitle"
          class="truncate text-xs text-[var(--text-muted)] hidden md:inline-block border-l border-[var(--border-subtle)] pl-2 ml-1"
        >
          {{ props.subtitle }}
        </span>
      </div>

      <!-- 左侧补充插槽 -->
      <slot name="left-extra" />
    </div>

    <!-- 右侧操作栏插槽 -->
    <div class="flex items-center gap-2 shrink-0">
      <slot name="actions" />
    </div>
  </header>
</template>
