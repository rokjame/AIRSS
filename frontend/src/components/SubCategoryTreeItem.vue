<script setup lang="ts">
import { computed } from 'vue'
import {
  DownOutlined,
  RightOutlined,
  FolderOutlined,
  FolderOpenOutlined,
  EditOutlined,
  DeleteOutlined,
  HolderOutlined,
} from '@ant-design/icons-vue'
import type { SubscriptionTreeNode } from '@/utils/category'
import { zoneAt, type DragSource, type DropTarget } from '@/utils/dragTree'

const props = defineProps<{
  node: SubscriptionTreeNode
  selectedKey: string
  expandedKeys: Set<string>
  /** 正在拖的节点：把自己画淡，并挡住「拖进自己的子孙」 */
  dragging: DragSource | null
  /** 当前落点，用来画插入线与高亮 */
  hint: DropTarget | null
}>()

const emit = defineEmits<{
  select: [key: string]
  toggle: [key: string]
  rename: [key: string]
  remove: [key: string]
  dragstart: [source: DragSource]
  dragend: []
  drop: [target: DropTarget]
  hover: [target: DropTarget | null]
}>()

const isDragged = computed<boolean>(
  () => props.dragging?.kind === 'category' && props.dragging.path === props.node.fullPath,
)

/**
 * 拖到自己或自己的子孙上时不能放：整段会搬进它自己内部，树会原地消失。
 * 提前判断，不靠松手时的兜底。
 */
const isSelfOrDescendant = computed<boolean>(() => {
  const source = props.dragging
  if (!source || source.kind !== 'category') return false
  return props.node.fullPath === source.path || props.node.fullPath.startsWith(`${source.path}/`)
})

const hintZone = computed<'before' | 'inside' | 'after' | null>(() => {
  const hint = props.hint
  if (!hint || hint.kind !== 'category' || hint.path !== props.node.fullPath) return null
  if (isSelfOrDescendant.value) return null
  return hint.zone
})

function onDragStart(event: DragEvent): void {
  emit('dragstart', { kind: 'category', path: props.node.fullPath })
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    // Firefox 不设数据就不派发 dragover
    event.dataTransfer.setData('text/plain', props.node.fullPath)
  }
}

function onDragEnd(): void {
  emit('dragend')
}

function onDragOver(event: DragEvent): void {
  if (!props.dragging || isSelfOrDescendant.value) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  const zone = zoneAt(event, event.currentTarget as HTMLElement, true)
  if (hintZone.value !== zone) {
    emit('hover', { kind: 'category', path: props.node.fullPath, zone })
  }
}

function onDrop(event: DragEvent): void {
  if (!props.dragging || isSelfOrDescendant.value) return
  event.preventDefault()
  emit('drop', {
    kind: 'category',
    path: props.node.fullPath,
    zone: zoneAt(event, event.currentTarget as HTMLElement, true),
  })
}
</script>

<template>
  <div class="space-y-0.5">
    <!--
      group/tree 挂在这一行而不是外层包裹 div：子分类递归渲染在外层里面，
      挂外层会让「悬停 技术」把它所有子分类的操作按钮一起点亮。
    -->
    <div
      class="group/tree relative w-full flex items-center justify-between py-2.5 pr-3 rounded-xl text-xs font-semibold spring-transition select-none border-l-3"
      :class="[
        selectedKey === node.fullPath
          ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
          : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border-transparent',
        isDragged ? 'opacity-40' : '',
        hintZone === 'inside'
          ? 'ring-2 ring-[var(--primary-color)]/45 bg-[var(--primary-color)]/10'
          : '',
      ]"
      :style="{ paddingLeft: `${(node.level - 1) * 12 + 10}px` }"
      :data-testid="`tree-node-${node.fullPath}`"
      @dragover="onDragOver"
      @drop="onDrop"
    >
      <!-- 插入线：落在这一行之前 / 之后 -->
      <span
        v-if="hintZone === 'before'"
        class="pointer-events-none absolute inset-x-2 top-0 h-[2px] rounded-full bg-[var(--primary-color)]"
      />
      <span
        v-if="hintZone === 'after'"
        class="pointer-events-none absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-[var(--primary-color)]"
      />

      <button
        type="button"
        class="flex items-center gap-1.5 truncate min-w-0 flex-1 text-left cursor-pointer"
        @click="emit('select', node.fullPath)"
      >
        <!-- 展开/折叠箭头 (当存在子节点时) -->
        <span
          v-if="node.children.length > 0"
          class="size-4 shrink-0 flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          @click.stop="emit('toggle', node.fullPath)"
        >
          <DownOutlined v-if="expandedKeys.has(node.fullPath)" class="text-[9px]" />
          <RightOutlined v-else class="text-[9px]" />
        </span>
        <span v-else class="w-4 shrink-0" />

        <component
          :is="selectedKey === node.fullPath || expandedKeys.has(node.fullPath) ? FolderOpenOutlined : FolderOutlined"
          class="text-xs shrink-0"
          :class="selectedKey === node.fullPath ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)]'"
        />
        <span class="truncate">{{ node.name }}</span>
      </button>

      <!--
        分类操作：拖动、改名、删除。只在悬停或选中时出现——
        分类名本身要占满宽度，常驻三个图标会让稍长的名字全被截断。
      -->
      <div class="flex items-center gap-1.5 shrink-0 text-[11px]">
        <div
          class="hidden items-center gap-0.5 group-hover/tree:flex"
          :class="selectedKey === node.fullPath ? 'flex' : ''"
        >
          <!--
            把手单独成一个元素而不是让整行可拖：整行可拖会让「点一下选中」
            变成拖拽抖动，也会抢走改名/删除按钮的按下手势。
          -->
          <span
            draggable="true"
            class="grid size-5 cursor-grab place-items-center rounded-md text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-raised)] active:cursor-grabbing"
            title="拖动调整分类位置"
            :aria-label="`拖动分类 ${node.fullPath}`"
            :data-testid="`drag-category-${node.fullPath}`"
            @dragstart.stop="onDragStart"
            @dragend.stop="onDragEnd"
          >
            <HolderOutlined class="text-[10px]" />
          </span>
          <button
            type="button"
            class="grid size-5 place-items-center rounded-md text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-raised)] cursor-pointer"
            title="重命名分类"
            :aria-label="`重命名分类 ${node.fullPath}`"
            :data-testid="`rename-category-${node.fullPath}`"
            @click.stop="emit('rename', node.fullPath)"
          >
            <EditOutlined class="text-[10px]" />
          </button>
          <button
            type="button"
            class="grid size-5 place-items-center rounded-md text-[var(--text-muted)] hover:text-rose-500 hover:bg-[var(--bg-surface-raised)] cursor-pointer"
            title="删除分类（订阅会回到上一级，不会退订）"
            :aria-label="`删除分类 ${node.fullPath}`"
            :data-testid="`delete-category-${node.fullPath}`"
            @click.stop="emit('remove', node.fullPath)"
          >
            <DeleteOutlined class="text-[10px]" />
          </button>
        </div>
        <span class="text-[var(--text-muted)] group-hover/tree:hidden">{{ node.feedCount }} 个源</span>
        <span
          v-if="node.unreadCount > 0"
          class="font-mono font-semibold px-1.5 py-0.2 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)]"
        >
          {{ node.unreadCount }} 未读
        </span>
      </div>
    </div>

    <!-- 递归展开子级分类 -->
    <div v-if="node.children.length > 0 && expandedKeys.has(node.fullPath)" class="space-y-0.5">
      <SubCategoryTreeItem
        v-for="child in node.children"
        :key="child.fullPath"
        :node="child"
        :selected-key="selectedKey"
        :expanded-keys="expandedKeys"
        :dragging="dragging"
        :hint="hint"
        @select="(k) => emit('select', k)"
        @toggle="(k) => emit('toggle', k)"
        @rename="(k) => emit('rename', k)"
        @remove="(k) => emit('remove', k)"
        @dragstart="(s) => emit('dragstart', s)"
        @dragend="() => emit('dragend')"
        @drop="(t) => emit('drop', t)"
        @hover="(t) => emit('hover', t)"
      />
    </div>
  </div>
</template>
