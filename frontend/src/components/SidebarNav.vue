<script setup lang="ts">
/**
 * 现代化左侧导航系统。
 * 融合 Ant Design 图标、毛玻璃质感、微动效与极简用户快捷操作浮层。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Tooltip as ATooltip,
  Popover as APopover,
} from 'ant-design-vue'
import {
  CompassOutlined,
  ReadOutlined,
  BookOutlined,
  FilterOutlined,
  BarChartOutlined,
  SettingOutlined,
  UserOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
} from '@ant-design/icons-vue'

import { useFeedStore, type Filter } from '@/stores/feed'
import { useSessionStore } from '@/stores/session'
import { useUiStore } from '@/stores/ui'
import AppBrandLogo from '@/components/illustrations/AppBrandLogo.vue'
import AssistantSparkArt from '@/components/illustrations/AssistantSparkArt.vue'
import CategoryTreeItem from '@/components/CategoryTreeItem.vue'
import FeedFavicon from '@/components/FeedFavicon.vue'
import NotificationCenter from '@/components/NotificationCenter.vue'
import { buildSubscriptionTree } from '@/utils/category'
import { useTreeDrag } from '@/utils/useTreeDrag'

const props = defineProps<{ collapsed?: boolean }>()
const emit = defineEmits<{ navigate: [] }>()

const route = useRoute()
const router = useRouter()
const feeds = useFeedStore()
const session = useSessionStore()
const ui = useUiStore()

/** 侧栏这棵树的拖拽状态；订阅页与管理页各有一份，互不干扰 */
const treeDrag = useTreeDrag()
const dragging = treeDrag.source
const dragHint = treeDrag.hint

const userMenuOpen = ref(false)
const expanded = ref<Set<string>>(new Set())

// 核心主导航：只留两个日常入口。全部 / 收藏 / 稍后读已经在列表头的四段筛选条里，
// 这两处重复会让侧栏显得空而长，用户明确要求删掉。
const nav = [
  { name: 'home', label: '今日主页', icon: CompassOutlined, badge: false, path: '/home' },
  { name: 'unread', label: '未读文章', icon: ReadOutlined, badge: true, path: '/unread' },
  { name: 'stats', label: '阅读统计', icon: BarChartOutlined, badge: false, path: '/stats' },
]

/**
 * 每个导航项对应的 filter。
 *
 * 只用于「正在读某篇文章」时判断侧栏哪一项高亮：详情页沿用进入前那一档筛选，
 * route 记不住它，只能看 store。
 */
const navFilter: Record<string, Filter> = {
  unread: 'unread',
  all: 'all',
  favorites: 'favorite',
  'read-later': 'read_later',
}

/** 规范化构建 1~5 级订阅多级树与统计 */
const subTree = computed(() => {
  return buildSubscriptionTree(feeds.subscriptions, feeds.unreadByFeed)
})

function toggleGroup(path: string): void {
  const next = new Set(expanded.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  expanded.value = next
}

function isNavActive(item: (typeof nav)[number]): boolean {
  if (item.name === 'home') {
    return route.name === 'home'
  }
  // 文章详情页沿用进入前那一档筛选（route 记不住它，只能看 store）
  if (route.name === 'article') {
    return navFilter[item.name] === feeds.filter
  }
  return route.name === item.name
}

async function handleNavClick(item: (typeof nav)[number]): Promise<void> {
  emit('navigate')
  if (item.name === 'home') {
    if (route.name !== 'home') {
      await router.push('/home')
    }
    return
  }
  if (item.name === 'stats') {
    await router.push(item.path)
    return
  }
  const filter = navFilter[item.name]
  if (filter) {
    await feeds.setView({ scope: 'all', feedId: null, category: '', filter, tag: '' })
  }
  if (route.name !== item.name) {
    await router.push(item.path)
  }
}

async function pickAll(): Promise<void> {
  emit('navigate')
  await feeds.setView({ scope: 'all', feedId: null, category: '' })
  if (route.name !== 'unread') await router.push({ name: 'unread' })
}

async function pickCategory(name: string): Promise<void> {
  emit('navigate')
  await feeds.setView({ scope: 'category', feedId: null, category: name })
  if (route.name !== 'unread') await router.push({ name: 'unread' })
}

async function pickFeed(id: number): Promise<void> {
  emit('navigate')
  await feeds.setView({ scope: 'feed', feedId: id, category: '' })
  if (route.name !== 'unread') await router.push({ name: 'unread' })
}

async function navigateTo(path: string): Promise<void> {
  userMenuOpen.value = false
  emit('navigate')
  await router.push(path)
}

/** 侧栏里没有「未分类」容器，把源拖到某个未分类源上就是留在未分类 */
function onUncategorizedDragOver(event: DragEvent): void {
  if (dragging.value?.kind !== 'feed') return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
}

function onUncategorizedDrop(event: DragEvent): void {
  if (dragging.value?.kind !== 'feed') return
  event.preventDefault()
  void treeDrag.drop({ kind: 'category', path: '', zone: 'inside' })
}

async function handleLogout() {
  userMenuOpen.value = false
  await session.logout()
  await router.replace({ name: 'login' })
}

onMounted(async () => {
  await Promise.all([feeds.loadSubscriptions(), feeds.loadCounts()])
  expanded.value = new Set(subTree.value.tree.map((node) => node.fullPath))
})
</script>

<template>
  <div class="flex h-full flex-col select-none text-[var(--text-primary)] bg-[var(--bg-surface-raised)]">
    <!-- 顶部品牌与折叠按钮 (基准线 56px - 60px) -->
    <div
      class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)]"
      :class="props.collapsed ? 'justify-center px-0' : 'px-3.5'"
    >
      <!-- 品牌徽标与 Typography -->
      <div
        v-if="!props.collapsed"
        class="flex min-w-0 items-center gap-2.5 cursor-pointer select-none hover:opacity-85 transition-opacity"
        data-testid="brand-home-link"
        @click="navigateTo('/home')"
      >
        <AppBrandLogo :size="28" class="shrink-0 shadow-xs" />
        <div class="flex min-w-0 flex-col">
          <div class="flex items-center gap-1.5">
            <span class="truncate text-base font-bold tracking-tight text-[var(--text-primary)]" style="font-family: var(--font-display)">
              AIRSS
            </span>
            <span class="rounded-full bg-[var(--primary-color)]/10 px-1.5 py-0.2 text-[10px] font-semibold text-[var(--primary-color)] leading-tight">
              AI
            </span>
          </div>
          <span class="truncate text-[10px] text-[var(--text-muted)] leading-tight">
            智能阅读器
          </span>
        </div>
      </div>
      <!-- 收缩状态：展开导航按钮 (带 Tooltip 提示) -->
      <div v-else class="flex justify-center items-center">
        <a-tooltip title="展开导航" placement="right">
          <button
            type="button"
            class="flex size-8 shrink-0 items-center justify-center rounded-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] active:scale-95 spring-transition cursor-pointer"
            aria-label="展开导航"
            data-testid="toggle-left"
            @click="ui.toggleLeft()"
          >
            <MenuUnfoldOutlined class="text-base text-[var(--primary-color)]" />
          </button>
        </a-tooltip>
      </div>

      <!-- 展开状态：收起导航按钮 -->
      <button
        v-if="!props.collapsed"
        type="button"
        class="flex size-7 shrink-0 items-center justify-center rounded-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] active:scale-95 spring-transition cursor-pointer"
        aria-label="收起导航"
        data-testid="toggle-left"
        @click="ui.toggleLeft()"
      >
        <MenuFoldOutlined class="text-xs" />
      </button>
    </div>

    <!-- 主导航区域 -->
    <nav class="flex shrink-0 flex-col gap-1 p-2">
      <template v-for="item in nav" :key="item.name">
        <a-tooltip :title="props.collapsed ? item.label : ''" placement="right">
          <button
            class="group relative flex h-10 w-full items-center gap-3 rounded-xl px-2.5 text-sm font-medium spring-transition cursor-pointer"
            :class="[
              isNavActive(item)
                ? 'bg-[var(--bg-surface-sunken)] text-[var(--primary-color)] font-semibold shadow-xs border border-[var(--border-subtle)]'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)]',
              props.collapsed ? 'justify-center px-0' : '',
            ]"
            :data-testid="`nav-${item.name}`"
            @click="handleNavClick(item)"
          >
            <component
              :is="item.icon"
              class="text-base shrink-0"
              :class="isNavActive(item) ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)] group-hover:text-[var(--text-primary)]'"
            />

            <span v-if="!props.collapsed" class="truncate flex-1 text-left">
              {{ item.label }}
            </span>

            <!-- 未读计数徽标 -->
            <span
              v-if="!props.collapsed && item.badge && feeds.unreadTotal > 0"
              class="rounded-full bg-[var(--primary-color)] px-2 py-0.5 text-[11px] font-semibold text-white shadow-xs"
              data-testid="unread-badge"
            >
              {{ feeds.unreadTotal > 999 ? '999+' : feeds.unreadTotal }}
            </span>
          </button>
        </a-tooltip>
      </template>
    </nav>

    <!-- 订阅树区域 (仅在展开状态可见) -->
    <div v-if="!props.collapsed" class="mt-1 flex min-h-0 flex-1 flex-col overflow-y-auto px-2 pb-2">
      <div class="px-2 py-1.5 text-[11px] font-semibold text-[var(--text-muted)] flex items-center justify-between">
        <span>订阅分类</span>
        <button
          class="text-xs hover:text-[var(--primary-color)] transition-colors cursor-pointer"
          @click="pickAll"
        >
          全部文章
        </button>
      </div>

      <div class="space-y-1">
        <!-- 递归渲染 1~5 级分类树 -->
        <CategoryTreeItem
          v-for="node in subTree.tree"
          :key="node.fullPath"
          :node="node"
          :expanded="expanded"
          :active-category="feeds.scope === 'category' ? feeds.category : ''"
          :active-feed-id="feeds.scope === 'feed' ? feeds.feedId : null"
          :dragging="dragging"
          :hint="dragHint"
          @toggle="toggleGroup"
          @pick-category="pickCategory"
          @pick-feed="pickFeed"
          @dragstart="treeDrag.start"
          @dragend="treeDrag.end"
          @hover="treeDrag.hover"
          @drop="treeDrag.drop"
        />

        <!-- 未分类订阅 -->
        <div v-if="subTree.uncategorized.length > 0" class="pt-2">
          <div class="px-2 py-1 text-[11px] font-medium text-[var(--text-muted)]">未分类</div>
          <button
            v-for="sub in subTree.uncategorized"
            :key="sub.feed_id"
            class="group flex h-7.5 w-full items-center justify-between rounded-xl px-2 text-left text-xs spring-transition cursor-pointer"
            :class="
              feeds.scope === 'feed' && feeds.feedId === sub.feed_id
                ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-medium'
                : 'text-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)]'
            "
            :data-testid="`sidebar-uncategorized-feed-${sub.feed_id}`"
            @click="pickFeed(sub.feed_id)"
            @dragover="onUncategorizedDragOver"
            @drop.stop="onUncategorizedDrop"
          >
            <div class="flex items-center gap-1.5 min-w-0 flex-1 mr-1">
              <FeedFavicon :image-url="sub.feed?.image_url" :title="sub.custom_title || sub.feed?.title" :size="14" />
              <span class="truncate">{{ sub.custom_title || sub.feed?.title || '订阅源' }}</span>
            </div>
            <span
              v-if="(feeds.unreadByFeed[sub.feed_id] ?? sub.unread_count ?? 0) > 0"
              class="rounded-full px-1.5 text-[10px] font-mono text-[var(--text-muted)]"
            >
              {{ feeds.unreadByFeed[sub.feed_id] ?? sub.unread_count }}
            </span>
          </button>
        </div>
      </div>
    </div>

    <!-- 底部：现代用户账户浮动卡片与模块入口 -->
    <div class="shrink-0 p-2.5 border-t border-[var(--border-subtle)]">
      <!--
        快捷次级操作入口：收纳订阅管理、AI 智库与通知中心，不再占用主导航主视线。
        图标在上、文字在下竖排：三格各约 56~66px 宽，横排时图标 + gap 之后只剩
        20 余 px，「订阅」「智库」会被 ellipsis 截掉（侧栏拖到 200px 时必然发生）。
      -->
      <div v-if="!props.collapsed" class="grid grid-cols-3 gap-1.5 mb-2">
        <a-tooltip title="订阅源管理">
          <button
            type="button"
            class="flex h-13 w-full flex-col items-center justify-center gap-0.5 rounded-xl px-1 text-xs font-medium border spring-transition cursor-pointer select-none"
            :class="
              route.path === '/subscriptions'
                ? 'text-[var(--primary-color)] font-semibold border-[var(--primary-color)]/40 bg-[var(--primary-color)]/10 shadow-xs'
                : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5'
            "
            data-testid="user-entry-subscriptions"
            aria-label="订阅源管理"
            @click="navigateTo('/subscriptions')"
          >
            <BookOutlined class="text-xs shrink-0" />
            <span class="whitespace-nowrap">订阅</span>
          </button>
        </a-tooltip>

        <a-tooltip title="AI 智库工作台">
          <button
            type="button"
            class="flex h-13 w-full flex-col items-center justify-center gap-0.5 rounded-xl px-1 text-xs font-medium border spring-transition cursor-pointer select-none"
            :class="
              route.path === '/ai'
                ? 'text-[var(--primary-color)] font-semibold border-[var(--primary-color)]/40 bg-[var(--primary-color)]/10 shadow-xs'
                : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5'
            "
            data-testid="user-entry-ai"
            aria-label="AI 智库工作台"
            @click="navigateTo('/ai')"
          >
            <AssistantSparkArt :size="13" class="shrink-0" />
            <span class="whitespace-nowrap">智库</span>
          </button>
        </a-tooltip>

        <NotificationCenter />
      </div>

      <a-popover
        v-model:open="userMenuOpen"
        placement="topLeft"
        trigger="click"
        overlay-class-name="user-menu-popover"
      >
        <template #content>
          <div class="w-60 p-1.5 space-y-1">
            <!-- 用户身份卡片 -->
            <div class="px-3 py-2.5 rounded-xl bg-[var(--bg-surface-sunken)] mb-1.5">
              <div class="flex items-center justify-between">
                <span class="font-bold truncate text-[var(--text-primary)] text-sm">
                  {{ session.user?.display_name || '读者' }}
                </span>
                <span
                  class="text-[10px] font-semibold px-2 py-0.5 rounded-full border"
                  :class="session.isAdmin ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] border-[var(--primary-color)]/20' : 'bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] border-[var(--border-subtle)]'"
                >
                  {{ session.isAdmin ? 'Admin' : 'Member' }}
                </span>
              </div>
              <div class="text-xs text-[var(--text-muted)] truncate mt-1">{{ session.user?.email }}</div>
            </div>

            <!-- 次级功能收纳入口 -->
            <button
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium spring-transition text-left cursor-pointer"
              :class="
                route.path === '/subscriptions'
                  ? 'text-[var(--primary-color)] font-semibold bg-[var(--primary-color)]/10'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)]'
              "
              data-testid="user-popover-subscriptions"
              @click="navigateTo('/subscriptions')"
            >
              <BookOutlined class="text-sm text-[var(--primary-color)]" />
              <span>订阅源管理</span>
            </button>

            <button
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium spring-transition text-left cursor-pointer"
              :class="
                route.path === '/rules'
                  ? 'text-[var(--primary-color)] font-semibold bg-[var(--primary-color)]/10'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)]'
              "
              data-testid="user-popover-rules"
              @click="navigateTo('/rules')"
            >
              <FilterOutlined class="text-sm text-[var(--primary-color)]" />
              <span>过滤规则</span>
            </button>

            <button
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium spring-transition text-left cursor-pointer"
              :class="
                route.path === '/ai'
                  ? 'text-[var(--primary-color)] font-semibold bg-[var(--primary-color)]/10'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)]'
              "
              data-testid="user-popover-ai"
              @click="navigateTo('/ai')"
            >
              <AssistantSparkArt :size="15" class="shrink-0" />
              <span>AI 智库工作台</span>
            </button>

            <div class="border-t border-[var(--border-subtle)] my-1" />

            <button
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] spring-transition text-left cursor-pointer"
              data-testid="user-popover-settings"
              @click="navigateTo('/settings')"
            >
              <SettingOutlined class="text-sm text-[var(--primary-color)]" />
              <span>系统设置</span>
            </button>

            <button
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] spring-transition text-left cursor-pointer"
              data-testid="user-popover-me"
              @click="navigateTo('/me')"
            >
              <UserOutlined class="text-sm text-[var(--text-muted)]" />
              <span>个人中心</span>
            </button>

            <div class="border-t border-[var(--border-subtle)] my-1" />

            <button
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium text-rose-500 hover:bg-rose-500/10 spring-transition text-left cursor-pointer"
              data-testid="user-popover-logout"
              @click="handleLogout"
            >
              <LogoutOutlined class="text-sm" />
              <span>退出登录</span>
            </button>
          </div>
        </template>

        <!-- 触发器按钮 -->
        <button
          class="flex w-full items-center gap-2.5 rounded-xl p-2 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border border-transparent hover:border-[var(--border-subtle)] spring-transition group cursor-pointer"
          :class="props.collapsed ? 'justify-center p-1.5' : ''"
          data-testid="user-profile-button"
        >
          <div
            class="size-8 rounded-full bg-[var(--primary-color)] text-white flex items-center justify-center text-xs font-bold shadow-xs shrink-0"
          >
            {{ (session.user?.display_name || session.user?.email || 'U')[0]?.toUpperCase() }}
          </div>
          <div v-if="!props.collapsed" class="min-w-0 flex-1">
            <div class="truncate font-semibold text-[var(--text-primary)]">
              {{ session.user?.display_name || '读者' }}
            </div>
            <div class="truncate text-[10px] text-[var(--text-muted)]">
              {{ session.isAdmin ? '系统管理员' : '标准读者' }}
            </div>
          </div>
          <span
            v-if="!props.collapsed && session.isAdmin"
            class="text-[10px] font-semibold px-1.5 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)]"
          >
            Admin
          </span>
        </button>
      </a-popover>
    </div>
  </div>
</template>
