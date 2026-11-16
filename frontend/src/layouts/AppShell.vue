<script setup lang="ts">
/**
 * 现代三栏外壳：左导航、中内容、右助手。
 * 融合亚克力高斯模糊材质、非线性物理拖拽手柄与自适应微动效。
 */
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { ArrowLeftOutlined } from '@ant-design/icons-vue'
import { Drawer as ADrawer } from 'ant-design-vue'

import AssistantPanel from '@/components/AssistantPanel.vue'
import PaneSplitter from '@/components/PaneSplitter.vue'
import SidebarNav from '@/components/SidebarNav.vue'
import ThemeDrawer from '@/components/ThemeDrawer.vue'
import { useFeedStore } from '@/stores/feed'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
const feeds = useFeedStore()

const leftStyle = computed(() => ({
  width: ui.isMobile ? '0px' : ui.leftCollapsed ? '64px' : `${ui.leftWidth}px`,
}))
// rightCollapsed 已经把「窄屏」算在内了，这里不用再判一次
const rightStyle = computed(() => ({ width: `${ui.rightWidth}px` }))

function onResize(): void {
  ui.resize(window.innerWidth)
}

onMounted(() => {
  window.addEventListener('resize', onResize)
  onResize()
  feeds.startPolling()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  feeds.stopPolling()
})

/**
 * 未读角标同步到浏览器标签与 PWA 图标
 */
watch(
  () => feeds.unreadTotal,
  (count) => {
    if (typeof document !== 'undefined') {
      document.title = count > 0 ? `(${count}) AIRSS` : 'AIRSS'
    }
    const badge = (navigator as Navigator & { setAppBadge?: (n?: number) => Promise<void> })
    if (typeof badge.setAppBadge !== 'function') return
    const task = count > 0 ? badge.setAppBadge(count) : badge.setAppBadge(0)
    task.catch(() => undefined)
  },
  { immediate: true },
)
</script>

<template>
  <div class="relative flex h-full w-full overflow-hidden bg-[var(--bg-surface)]">
    <!-- 全局现代环境微光氛围斑 -->
    <div class="ambient-glow" />

    <!-- 左：桌面端导航栏 (实底面板 + 细边框，避免整列高斯模糊产生巨大合成层) -->
    <aside
      v-if="!ui.isMobile"
      class="relative z-10 flex min-w-0 shrink-0 flex-col overflow-hidden border-r border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]"
      :class="ui.isDragging ? 'transition-none' : 'transition-[width] duration-250 ease-[var(--ease-spring)]'"
      :style="leftStyle"
      data-testid="sidebar-left"
    >
      <SidebarNav :collapsed="ui.leftCollapsed" />

      <!-- 拖拽手柄：支持实时位移与双击复位；给中间的列表+正文留够位置 -->
      <PaneSplitter v-if="!ui.leftCollapsed" side="left" position="right" />
    </aside>

    <!-- 移动端抽屉：Ant Design 原生物理滑入，100% 实底不透光，极速硬件加速 -->
    <a-drawer
      v-if="ui.isMobile"
      v-model:open="ui.drawerOpen"
      placement="left"
      :closable="false"
      :width="288"
      :body-style="{ padding: '0', height: '100%', overflow: 'hidden', backgroundColor: 'var(--bg-surface-raised)' }"
      :header-style="{ display: 'none' }"
      root-class-name="mobile-sidebar-drawer"
    >
      <div data-testid="sidebar-drawer" class="h-full bg-[var(--bg-surface-raised)]">
        <SidebarNav :collapsed="false" @navigate="ui.drawerOpen = false" />
      </div>
    </a-drawer>

    <!-- 中：内容展示区 -->
    <main class="relative z-10 flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--bg-surface)]">
      <slot />
    </main>

    <!-- 右：AI 智能助手 (实底面板，模糊只留在头部条上) -->
    <aside
      class="relative z-10 min-w-0 shrink-0 overflow-hidden border-l border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]"
      :class="ui.isDragging ? 'transition-none' : 'transition-[width] duration-250 ease-[var(--ease-spring)]'"
      :style="rightStyle"
      data-testid="sidebar-right"
    >
      <AssistantPanel v-if="!ui.isNarrow && !ui.rightCollapsed" />
      <PaneSplitter v-if="!ui.isNarrow && !ui.rightCollapsed" side="right" position="left" />
    </aside>

    <!-- 手机端助手全屏滑入页 (带右侧物理滑入动画与沉浸式顶栏) -->
    <Transition name="assistant-slide">
      <div
        v-if="ui.isMobile && ui.assistantOpen"
        class="fixed inset-0 z-50 flex flex-col bg-[var(--bg-surface)]"
        data-testid="assistant-fullscreen"
      >
        <header class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-3 glass-header">
          <div class="flex items-center gap-2">
            <button
              class="flex size-9 items-center justify-center rounded-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] active:scale-95 spring-transition cursor-pointer"
              aria-label="关闭助手"
              @click="ui.assistantOpen = false"
            >
              <ArrowLeftOutlined class="text-base" />
            </button>
            <span class="text-sm font-bold text-[var(--text-primary)]">AI 智能伴读助手</span>
          </div>
          <button
            class="text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] px-2 py-1 cursor-pointer font-medium"
            @click="ui.assistantOpen = false"
          >
            关闭
          </button>
        </header>
        <div class="min-h-0 flex-1">
          <AssistantPanel />
        </div>
      </div>
    </Transition>

    <!-- 全局挂载主题偏好抽屉 -->
    <ThemeDrawer />
  </div>
</template>
