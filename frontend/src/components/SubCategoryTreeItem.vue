<script setup lang="ts">
import { DownOutlined, RightOutlined, FolderOutlined, FolderOpenOutlined } from '@ant-design/icons-vue'
import type { SubscriptionTreeNode } from '@/utils/category'

defineProps<{
  node: SubscriptionTreeNode
  selectedKey: string
  expandedKeys: Set<string>
}>()

const emit = defineEmits<{
  select: [key: string]
  toggle: [key: string]
}>()
</script>

<template>
  <div class="space-y-0.5">
    <button
      type="button"
      class="w-full flex items-center justify-between py-2.5 pr-3 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
      :class="
        selectedKey === node.fullPath
          ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
          : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border-transparent'
      "
      :style="{ paddingLeft: `${(node.level - 1) * 12 + 10}px` }"
      @click="emit('select', node.fullPath)"
    >
      <div class="flex items-center gap-1.5 truncate min-w-0">
        <!-- 展开/折叠箭头 (当存在子节点时) -->
        <button
          v-if="node.children.length > 0"
          type="button"
          class="size-4 shrink-0 flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          @click.stop="emit('toggle', node.fullPath)"
        >
          <DownOutlined v-if="expandedKeys.has(node.fullPath)" class="text-[9px]" />
          <RightOutlined v-else class="text-[9px]" />
        </button>
        <span v-else class="w-4 shrink-0" />

        <component
          :is="selectedKey === node.fullPath || expandedKeys.has(node.fullPath) ? FolderOpenOutlined : FolderOutlined"
          class="text-xs shrink-0"
          :class="selectedKey === node.fullPath ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)]'"
        />
        <span class="truncate">{{ node.name }}</span>
      </div>

      <div class="flex items-center gap-1.5 shrink-0 text-[11px]">
        <span class="text-[var(--text-muted)]">{{ node.feedCount }} 个源</span>
        <span
          v-if="node.unreadCount > 0"
          class="font-mono font-semibold px-1.5 py-0.2 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)]"
        >
          {{ node.unreadCount }} 未读
        </span>
      </div>
    </button>

    <!-- 递归展开子级分类 -->
    <div v-if="node.children.length > 0 && expandedKeys.has(node.fullPath)" class="space-y-0.5">
      <SubCategoryTreeItem
        v-for="child in node.children"
        :key="child.fullPath"
        :node="child"
        :selected-key="selectedKey"
        :expanded-keys="expandedKeys"
        @select="(k) => emit('select', k)"
        @toggle="(k) => emit('toggle', k)"
      />
    </div>
  </div>
</template>
