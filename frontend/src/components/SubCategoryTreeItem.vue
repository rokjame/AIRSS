<script setup lang="ts">
import {
  DownOutlined,
  RightOutlined,
  FolderOutlined,
  FolderOpenOutlined,
  EditOutlined,
  DeleteOutlined,
} from '@ant-design/icons-vue'
import type { SubscriptionTreeNode } from '@/utils/category'

defineProps<{
  node: SubscriptionTreeNode
  selectedKey: string
  expandedKeys: Set<string>
}>()

const emit = defineEmits<{
  select: [key: string]
  toggle: [key: string]
  rename: [key: string]
  remove: [key: string]
}>()
</script>

<template>
  <div class="space-y-0.5">
    <!--
      group/tree 挂在这一行而不是外层包裹 div：子分类递归渲染在外层里面，
      挂外层会让「悬停 技术」把它所有子分类的操作按钮一起点亮。
    -->
    <div
      class="group/tree w-full flex items-center justify-between py-2.5 pr-3 rounded-xl text-xs font-semibold spring-transition select-none border-l-3"
      :class="
        selectedKey === node.fullPath
          ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
          : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border-transparent'
      "
      :style="{ paddingLeft: `${(node.level - 1) * 12 + 10}px` }"
    >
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
        分类操作：改名与删除。只在悬停或选中时出现——
        分类名本身要占满宽度，常驻两个图标会让稍长的名字全被截断。
      -->
      <div class="flex items-center gap-1.5 shrink-0 text-[11px]">
        <div
          class="hidden items-center gap-0.5 group-hover/tree:flex"
          :class="selectedKey === node.fullPath ? 'flex' : ''"
        >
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
        @select="(k) => emit('select', k)"
        @toggle="(k) => emit('toggle', k)"
        @rename="(k) => emit('rename', k)"
        @remove="(k) => emit('remove', k)"
      />
    </div>
  </div>
</template>
