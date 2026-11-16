<script setup lang="ts">
/**
 * 物理分栏拖拽手柄组件。
 *
 * 赋予各模块自由微调宽度的能力，支持：
 * 1. 硬件级 60/120fps 瞬时位移响应（拖拽时全局禁用 CSS 过渡动画，消除迟滞）；
 * 2. 指针捕获（setPointerCapture），即使快速滑出屏幕边界也不会丢失拖拽；
 * 3. 双击手柄快速复位至系统推荐默认宽度；
 * 4. 悬浮与拖拽时的现代光学发光微反馈。
 */
import { ref } from 'vue'
import { Tooltip as ATooltip } from 'ant-design-vue'
import { useUiStore } from '@/stores/ui'

const props = withDefaults(
  defineProps<{
    side: 'left' | 'list' | 'right'
    position?: 'left' | 'right'
  }>(),
  {
    position: 'right',
  },
)

const ui = useUiStore()
const isLocalDragging = ref(false)

let startX = 0
let initialWidth = 0

function onPointerDown(e: PointerEvent): void {
  // 只响应鼠标左键或触控
  if (e.button !== 0 && e.pointerType === 'mouse') return

  const target = e.currentTarget as HTMLElement
  if (target && target.setPointerCapture) {
    try {
      target.setPointerCapture(e.pointerId)
    } catch {
      // ignore
    }
  }

  isLocalDragging.value = true
  ui.isDragging = true
  startX = e.clientX

  if (props.side === 'left') {
    initialWidth = ui.leftWidth
  } else if (props.side === 'list') {
    initialWidth = ui.listWidth
  } else if (props.side === 'right') {
    initialWidth = ui.rightWidth
  }

  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
}

function onPointerMove(e: PointerEvent): void {
  if (!isLocalDragging.value) return

  const delta = e.clientX - startX

  // 上限交给 store：它知道窗口宽度和另两栏现在占了多少，
  // 在这里再夹一次会因为拿到的是栏位自身的宽度而算错。
  if (props.side === 'left') {
    ui.setLeftWidth(initialWidth + delta)
  } else if (props.side === 'list') {
    ui.setListWidth(initialWidth + delta)
  } else if (props.side === 'right') {
    // 右栏是从右向左伸展，向左拉（delta < 0）为增大宽度
    ui.setRightWidth(initialWidth - delta)
  }
}

function onPointerUp(e: PointerEvent): void {
  if (!isLocalDragging.value) return
  isLocalDragging.value = false
  ui.isDragging = false

  const target = e.currentTarget as HTMLElement
  if (target && target.releasePointerCapture) {
    try {
      target.releasePointerCapture(e.pointerId)
    } catch {
      // ignore
    }
  }

  document.body.style.cursor = ''
  document.body.style.userSelect = ''
}

function onDoubleClick(): void {
  ui.resetWidth(props.side)
}
</script>

<template>
  <!--
    手柄完全落在栏位内部：父容器有 overflow-hidden，任何负偏移都会被裁掉，
    只剩下半条可点的热区。视觉指示线贴着栏位内边缘，看起来仍在分界线上。
  -->
  <a-tooltip title="按住拖动调整宽度，双击快速复位默认宽度">
    <div
      class="group absolute inset-y-0 z-30 flex w-2.5 cursor-col-resize select-none items-center justify-center transition-colors"
      :class="props.position === 'left' ? 'left-0' : 'right-0'"
      role="separator"
      :aria-label="`调整${props.side === 'left' ? '导航栏' : props.side === 'list' ? '文章列表' : 'AI助手'}宽度`"
      @pointerdown.prevent="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
      @dblclick="onDoubleClick"
    >
      <!--
        中心高光胶囊指示线。
        默认就画一条很淡的线——手柄全透明的话，用户根本不知道这里能拖，
        会以为宽度是写死的。悬浮时变亮变长，拖拽时再加光晕。
      -->
      <div
        class="w-0.5 rounded-full spring-transition"
        :class="[
          isLocalDragging
            ? 'h-16 bg-[var(--primary-color)]'
            : 'h-7 bg-[var(--text-muted)]/45 group-hover:h-11 group-hover:bg-[var(--primary-color)]/70',
        ]"
      />
    </div>
  </a-tooltip>
</template>
