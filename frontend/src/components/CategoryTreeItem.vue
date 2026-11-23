<script setup lang="ts">
import { computed } from 'vue'
import {
  DownOutlined,
  RightOutlined,
  FolderOutlined,
  FolderOpenOutlined,
} from '@ant-design/icons-vue'
import type { SubscriptionTreeNode } from '@/utils/category'
import FeedFavicon from '@/components/FeedFavicon.vue'
import { zoneAt, type DragSource, type DropTarget } from '@/utils/dragTree'

const props = defineProps<{
  node: SubscriptionTreeNode
  expanded: Set<string>
  activeCategory: string
  activeFeedId: number | null
  /** 正在拖的节点：把自己画淡，并挡住「拖进自己的子孙」 */
  dragging?: DragSource | null | undefined
  /** 当前落点，用来画插入线与高亮 */
  hint?: DropTarget | null | undefined
}>()

const emit = defineEmits<{
  toggle: [path: string]
  pickCategory: [path: string]
  pickFeed: [id: number]
  dragstart: [source: DragSource]
  dragend: []
  drop: [target: DropTarget]
  hover: [target: DropTarget | null]
}>()

const dragSource = computed<DragSource | null>(() => props.dragging ?? null)

const isDragged = computed<boolean>(
  () => dragSource.value?.kind === 'category' && dragSource.value.path === props.node.fullPath,
)

const isSelfOrDescendant = computed<boolean>(() => {
  const source = dragSource.value
  if (!source || source.kind !== 'category') return false
  return props.node.fullPath === source.path || props.node.fullPath.startsWith(`${source.path}/`)
})

const hintZone = computed<'before' | 'inside' | 'after' | null>(() => {
  const hint = props.hint
  if (!hint || hint.kind !== 'category' || hint.path !== props.node.fullPath) return null
  if (isSelfOrDescendant.value) return null
  return hint.zone
})

function beginDrag(event: DragEvent, source: DragSource): void {
  emit('dragstart', source)
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', String(source.kind === 'feed' ? source.feedId : source.path))
  }
}

function onCategoryDragOver(event: DragEvent): void {
  if (!dragSource.value || isSelfOrDescendant.value) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  const zone = zoneAt(event, event.currentTarget as HTMLElement, true)
  if (hintZone.value !== zone) {
    emit('hover', { kind: 'category', path: props.node.fullPath, zone })
  }
}

function onCategoryDrop(event: DragEvent): void {
  if (!dragSource.value || isSelfOrDescendant.value) return
  event.preventDefault()
  emit('drop', {
    kind: 'category',
    path: props.node.fullPath,
    zone: zoneAt(event, event.currentTarget as HTMLElement, true),
  })
}

/**
 * 源行只分前后两段：把源拖到另一个源身上只表示「排它前面/后面」，
 * 它跟着那个源所在的分类走。
 */
function onFeedDragOver(event: DragEvent, feedId: number): void {
  if (!dragSource.value) return
  if (dragSource.value.kind === 'feed' && dragSource.value.feedId === feedId) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  emit('hover', {
    kind: 'feed',
    feedId,
    zone: zoneAt(event, event.currentTarget as HTMLElement, false) === 'after' ? 'after' : 'before',
  })
}

function onFeedDrop(event: DragEvent, feedId: number): void {
  if (!dragSource.value) return
  if (dragSource.value.kind === 'feed' && dragSource.value.feedId === feedId) return
  event.preventDefault()
  emit('drop', {
    kind: 'feed',
    feedId,
    zone: zoneAt(event, event.currentTarget as HTMLElement, false) === 'after' ? 'after' : 'before',
  })
}
</script>

<template>
  <div class="space-y-0.5">
    <!-- 分类节点 -->
    <div
      class="group relative flex h-8 items-center justify-between rounded-xl px-2 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] spring-transition cursor-pointer select-none"
      :class="[
        activeCategory === node.fullPath
          ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold'
          : '',
        isDragged ? 'opacity-40' : '',
        hintZone === 'inside' ? 'ring-2 ring-[var(--primary-color)]/45 bg-[var(--primary-color)]/10' : '',
      ]"
      :style="{ paddingLeft: `${(node.level - 1) * 12 + 8}px` }"
      :data-testid="`sidebar-node-${node.fullPath}`"
      @click="emit('pickCategory', node.fullPath)"
      @dragover="onCategoryDragOver"
      @drop="onCategoryDrop"
    >
      <span
        v-if="hintZone === 'before'"
        class="pointer-events-none absolute inset-x-1 top-0 h-[2px] rounded-full bg-[var(--primary-color)]"
      />
      <span
        v-if="hintZone === 'after'"
        class="pointer-events-none absolute inset-x-1 bottom-0 h-[2px] rounded-full bg-[var(--primary-color)]"
      />

      <div class="flex items-center gap-1.5 min-w-0">
        <!--
          分类整行可拖（不像订阅页那样另放把手）：侧栏本来就只有 8px 内边距，
          再塞一个把手会把分类名挤出去。单击是选中、按住拖动才是排序，
          浏览器天然区分这两者。
        -->
        <span
          draggable="true"
          class="flex min-w-0 items-center gap-1.5"
          @dragstart.stop="(event: DragEvent) => beginDrag(event, { kind: 'category', path: node.fullPath })"
          @dragend.stop="() => emit('dragend')"
        >
          <!-- 展开/收起按钮：当有子分类或有直接订阅源时显示 -->
          <button
            v-if="node.children.length > 0 || node.subs.length > 0"
            type="button"
            class="size-4 flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer shrink-0"
            @click.stop="emit('toggle', node.fullPath)"
          >
            <DownOutlined v-if="expanded.has(node.fullPath)" class="text-[9px]" />
            <RightOutlined v-else class="text-[9px]" />
          </button>
          <span v-else class="w-4 shrink-0" />

          <component
            :is="expanded.has(node.fullPath) ? FolderOpenOutlined : FolderOutlined"
            class="text-xs shrink-0"
            :class="activeCategory === node.fullPath ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)]'"
          />
          <span class="truncate">{{ node.name }}</span>
        </span>
      </div>

      <!-- 未读数 -->
      <span
        v-if="node.unreadCount > 0"
        class="rounded-full bg-[var(--bg-surface-sunken)] px-1.5 py-0.5 text-[10px] font-mono text-[var(--text-muted)]"
      >
        {{ node.unreadCount }}
      </span>
    </div>

    <!-- 展开内容：先递归子分类，再展示直接订阅源 -->
    <div v-if="expanded.has(node.fullPath)" class="space-y-0.5">
      <!-- 递归子分类 -->
      <CategoryTreeItem
        v-for="child in node.children"
        :key="child.fullPath"
        :node="child"
        :expanded="expanded"
        :active-category="activeCategory"
        :active-feed-id="activeFeedId"
        :dragging="dragSource"
        :hint="hint ?? null"
        @toggle="(p) => emit('toggle', p)"
        @pick-category="(p) => emit('pickCategory', p)"
        @pick-feed="(id) => emit('pickFeed', id)"
        @dragstart="(s) => emit('dragstart', s)"
        @dragend="() => emit('dragend')"
        @drop="(t) => emit('drop', t)"
        @hover="(t) => emit('hover', t)"
      />

      <!-- 直属订阅源。可拖到别的分类，也可在同分类里调前后。 -->
      <div
        v-for="sub in node.subs"
        :key="sub.feed_id"
        class="group relative flex h-7.5 w-full items-center justify-between rounded-xl px-2 text-left text-xs spring-transition select-none"
        :class="[
          activeFeedId === sub.feed_id
            ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-medium'
            : 'text-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)]',
          dragSource?.kind === 'feed' && dragSource.feedId === sub.feed_id ? 'opacity-40' : '',
        ]"
        :style="{ paddingLeft: `${node.level * 12 + 16}px` }"
        :data-testid="`sidebar-feed-${sub.feed_id}`"
        @dragover="onFeedDragOver($event, sub.feed_id)"
        @drop="onFeedDrop($event, sub.feed_id)"
      >
        <span
          v-if="
            hint &&
            hint.kind === 'feed' &&
            hint.feedId === sub.feed_id &&
            !(dragSource?.kind === 'feed' && dragSource.feedId === sub.feed_id)
          "
          class="pointer-events-none absolute inset-x-1 h-[2px] rounded-full bg-[var(--primary-color)]"
          :class="hint.zone === 'after' ? 'bottom-0' : 'top-0'"
        />
        <button
          type="button"
          class="flex min-w-0 flex-1 items-center gap-1.5 text-left cursor-pointer"
          draggable="true"
          @click="emit('pickFeed', sub.feed_id)"
          @dragstart.stop="(event: DragEvent) => beginDrag(event, { kind: 'feed', feedId: sub.feed_id })"
          @dragend.stop="() => emit('dragend')"
        >
          <FeedFavicon
            :image-url="sub.feed?.image_url"
            :title="sub.custom_title || sub.feed?.title"
            :size="14"
          />
          <span class="truncate">{{ sub.custom_title || sub.feed?.title || '订阅源' }}</span>
        </button>
        <span
          v-if="(sub.unread_count || 0) > 0"
          class="rounded-full px-1.5 text-[10px] font-mono shrink-0"
          :class="
            activeFeedId === sub.feed_id
              ? 'text-[var(--primary-color)] font-semibold'
              : 'text-[var(--text-muted)]'
          "
        >
          {{ sub.unread_count }}
        </span>
      </div>
    </div>
  </div>
</template>
