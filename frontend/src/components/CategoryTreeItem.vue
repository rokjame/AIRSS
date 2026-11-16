<script setup lang="ts">
import { DownOutlined, RightOutlined, FolderOutlined, FolderOpenOutlined } from '@ant-design/icons-vue'
import type { SubscriptionTreeNode } from '@/utils/category'
import FeedFavicon from '@/components/FeedFavicon.vue'

defineProps<{
  node: SubscriptionTreeNode
  expanded: Set<string>
  activeCategory: string
  activeFeedId: number | null
}>()

const emit = defineEmits<{
  toggle: [path: string]
  pickCategory: [path: string]
  pickFeed: [id: number]
}>()
</script>

<template>
  <div class="space-y-0.5">
    <!-- 分类节点 -->
    <div
      class="group flex h-8 items-center justify-between rounded-xl px-2 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] spring-transition cursor-pointer select-none"
      :class="
        activeCategory === node.fullPath
          ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold'
          : ''
      "
      :style="{ paddingLeft: `${(node.level - 1) * 12 + 8}px` }"
      @click="emit('pickCategory', node.fullPath)"
    >
      <div class="flex items-center gap-1.5 min-w-0">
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
        @toggle="(p) => emit('toggle', p)"
        @pick-category="(p) => emit('pickCategory', p)"
        @pick-feed="(id) => emit('pickFeed', id)"
      />

      <!-- 直属订阅源 -->
      <button
        v-for="sub in node.subs"
        :key="sub.feed_id"
        class="group flex h-7.5 w-full items-center justify-between rounded-xl px-2 text-left text-xs spring-transition cursor-pointer select-none"
        :class="
          activeFeedId === sub.feed_id
            ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-medium'
            : 'text-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)]'
        "
        :style="{ paddingLeft: `${node.level * 12 + 16}px` }"
        @click="emit('pickFeed', sub.feed_id)"
      >
        <div class="flex items-center gap-1.5 min-w-0 flex-1 mr-1">
          <FeedFavicon :image-url="sub.feed?.image_url" :title="sub.custom_title || sub.feed?.title" :size="14" />
          <span class="truncate">{{ sub.custom_title || sub.feed?.title || '订阅源' }}</span>
        </div>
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
      </button>
    </div>
  </div>
</template>
