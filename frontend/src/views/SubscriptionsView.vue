<script setup lang="ts">
/**
 * 现代订阅管理中心：
 * 包含添加订阅、分类调整、权重排序、即时抓取刷新、公共发现目录与源可用性监控。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  PlusOutlined,
  CompassOutlined,
  AppstoreOutlined,
  ReloadOutlined,
  EditOutlined,
  DeleteOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  SearchOutlined,
  ExclamationCircleOutlined,
  CheckCircleOutlined,
  ReadOutlined,
  FolderOutlined,
  HolderOutlined,
} from '@ant-design/icons-vue'
import {
  Tag as ATag,
  Popconfirm as APopconfirm,
  Tooltip as ATooltip,
  Modal as AModal,
  message,
} from 'ant-design-vue'

import PageHeader from '@/components/PageHeader.vue'
import SubCategoryTreeItem from '@/components/SubCategoryTreeItem.vue'
import FeedFavicon from '@/components/FeedFavicon.vue'
import CategoryPicker from '@/components/CategoryPicker.vue'
import { api, ApiError, type CatalogItem, type DiscoveredFeed, type Feed, type Subscription } from '@/api'
import { useFeedStore } from '@/stores/feed'
import { useSessionStore } from '@/stores/session'
import { buildSubscriptionTree, validateCategoryDepth } from '@/utils/category'
import { useTreeDrag } from '@/utils/useTreeDrag'
import type { DropTarget } from '@/utils/dragTree'

const feeds = useFeedStore()
const session = useSessionStore()
const router = useRouter()

/**
 * 左侧分类树与右侧卡片列表共用一份拖拽状态：
 * 从左边拖到右边（或反过来）都要认得出「正在拖什么」。
 */
const treeDrag = useTreeDrag()
const dragging = treeDrag.source
const dragHint = treeDrag.hint

async function openReading(sub: Subscription): Promise<void> {
  await feeds.setView({ scope: 'feed', feedId: sub.feed_id, category: '' })
  await router.push({ name: 'unread' })
}

async function openCategoryReading(categoryName: string): Promise<void> {
  if (categoryName && categoryName !== '__all__' && categoryName !== '__uncategorized__') {
    await feeds.setView({ scope: 'category', category: categoryName, feedId: null })
  } else {
    await feeds.setView({ scope: 'all', feedId: null, category: '' })
  }
  await router.push({ name: 'unread' })
}

const selectedCategoryKey = ref<string>('__all__')
const categoryTreeExpanded = ref<Set<string>>(new Set())

function toggleCategoryExpand(path: string): void {
  const next = new Set(categoryTreeExpanded.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  categoryTreeExpanded.value = next
}

/** 规范化构建 1~5 级订阅源多级树与统计 */
const subTree = computed(() => {
  return buildSubscriptionTree(feeds.subscriptions || [], feeds.unreadByFeed || {})
})

function matchesCategoryPrefix(subCat: string, targetCat: string): boolean {
  if (!subCat) return false
  if (subCat === targetCat) return true
  return subCat.startsWith(targetCat + '/') || subCat.startsWith(targetCat + '-')
}

const totalUnreadCount = computed(() =>
  (feeds.subscriptions || []).reduce((acc, cur) => acc + (cur.unread_count || 0), 0),
)

const activeSubs = computed<Subscription[]>(() => {
  const all = feeds.subscriptions || []
  if (selectedCategoryKey.value === '__all__') return sortByPosition(all)
  if (selectedCategoryKey.value === '__uncategorized__') {
    return sortByPosition(all.filter((s) => !Boolean((s.category || '').trim())))
  }
  return sortByPosition(
    all.filter((s) => matchesCategoryPrefix((s.category || '').trim(), selectedCategoryKey.value)),
  )
})

/**
 * 卡片按自己的 position 排。
 *
 * store 里的数组顺序是接口返回的「按分类名分组」，拖拽只改了 position 字段，
 * 不重排数组；这里不排的话，松手后库里顺序变了、屏幕上一动不动。
 */
function sortByPosition(list: Subscription[]): Subscription[] {
  return [...list].sort((a, b) => a.position - b.position || a.feed_id - b.feed_id)
}

const activeDisplayName = computed<string>(() => {
  if (selectedCategoryKey.value === '__all__') return '全部订阅源'
  if (selectedCategoryKey.value === '__uncategorized__') return '未分类 / 默认分组'
  return selectedCategoryKey.value
})

const activeUnreadCount = computed<number>(() => {
  return activeSubs.value.reduce(
    (sum, s) => sum + (feeds.unreadByFeed[s.feed_id] ?? s.unread_count ?? 0),
    0,
  )
})

function selectCategory(catKey: string): void {
  selectedCategoryKey.value = catKey
  if (catKey !== '__all__' && catKey !== '__uncategorized__') {
    category.value = catKey
  } else {
    category.value = ''
  }
}

/**
 * 已有分类的完整路径（含中间层级），供输入框联想去重。
 *
 * 直接用树里的 fullPath：它已经在 buildSubscriptionTree 里规范化过（分隔符
 * 统一成「/」、层级截到 5 级），比自己再切一遍字符串可靠。
 */
const categorySuggestions = computed<string[]>(() => {
  const out: string[] = []
  const walk = (nodes: typeof subTree.value.tree): void => {
    for (const node of nodes) {
      out.push(node.fullPath)
      walk(node.children)
    }
  }
  walk(subTree.value.tree)
  return out.sort((a, b) => a.localeCompare(b, 'zh-CN'))
})

const url = ref('')
const category = ref('')
const adding = ref(false)
const addError = ref('')
/** 加源被 SSRF 拦下时，直接给一个跳到开关的入口，别让用户自己翻设置 */
const addBlockedByPolicy = computed(
  () => addError.value.includes('允许订阅内网与自建源') || addError.value.includes('内网或保留地址'),
)
// 添加失败时的兜底：贴的可能是首页而不是源地址，去找找它背后有没有源
const discovering = ref(false)
const candidates = ref<DiscoveredFeed[]>([])

const tab = ref<'mine' | 'catalog'>('mine')
const catalog = ref<CatalogItem[]>([])
const catalogQuery = ref('')
const catalogError = ref('')
const catalogLoading = ref(false)

const editing = ref<number | null>(null)
const editCategory = ref('')
const editTitle = ref('')
const editViewMode = ref('')

/** 行内标签：只有源自己的覆盖值才显示，跟随全局时留空不占位。 */
function viewModeLabel(value: string): string {
  if (value === 'rendered') return '纯正文'
  if (value === 'webpage') return '原网页'
  return ''
}

onMounted(async () => {
  await feeds.refreshAll()
  categoryTreeExpanded.value = new Set(subTree.value.tree.map((node) => node.fullPath))
})

async function add(): Promise<void> {
  if (!url.value.trim() || adding.value) return
  if (category.value.trim()) {
    const depthCheck = validateCategoryDepth(category.value.trim())
    if (!depthCheck.valid) {
      addError.value = depthCheck.error || '分类层级最多限制 5 级'
      message.error(addError.value)
      return
    }
  }
  adding.value = true
  addError.value = ''
  candidates.value = []
  try {
    await feeds.subscribe(url.value.trim(), category.value.trim())
    url.value = ''
    category.value = ''
    message.success('订阅已成功添加')
  } catch (exc) {
    addError.value = exc instanceof ApiError ? exc.message : '添加失败'
    message.error(addError.value)
    // 最常见的原因是把首页当成了源地址，顺手找一次，别让用户自己翻源码
    void runDiscovery(url.value.trim())
  } finally {
    adding.value = false
  }
}

/** 跳到设置页的高级设置并高亮抓取开关（管理员才可用） */
async function openPrivateToggle(): Promise<void> {
  if (!session.isAdmin) return
  await router.push({ name: 'settings', query: { tab: 'advanced' } })
}

async function runDiscovery(target: string): Promise<void> {
  if (!target || discovering.value) return
  discovering.value = true
  try {
    const result = await api.discoverFeeds(target)
    candidates.value = result.candidates
    if (result.candidates.length > 0) {
      message.info(`在这个地址下发现了 ${result.candidates.length} 个可用的源`)
    }
  } catch {
    // 发现失败不影响主流程：原来的错误提示还在，用户可以直接改地址重试
  } finally {
    discovering.value = false
  }
}

async function subscribeCandidate(item: DiscoveredFeed): Promise<void> {
  try {
    await feeds.subscribe(item.url, category.value.trim())
    candidates.value = []
    url.value = ''
    addError.value = ''
    message.success(`已订阅「${item.title}」`)
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '订阅失败')
  }
}

async function loadCatalog(): Promise<void> {
  catalogLoading.value = true
  catalogError.value = ''
  try {
    catalog.value = await api.catalog(catalogQuery.value.trim())
  } catch (exc) {
    catalogError.value = exc instanceof ApiError ? exc.message : '目录加载失败'
  } finally {
    catalogLoading.value = false
  }
}

async function switchTab(next: 'mine' | 'catalog'): Promise<void> {
  tab.value = next
  if (next === 'catalog' && catalog.value.length === 0) await loadCatalog()
}

async function subscribeCatalog(item: CatalogItem): Promise<void> {
  try {
    await api.subscribe({ feed_id: item.feed.id })
    await feeds.refreshAll()
    await loadCatalog()
    message.success('已成功订阅该源')
  } catch (exc) {
    catalogError.value = exc instanceof ApiError ? exc.message : '订阅失败'
    message.error(catalogError.value)
  }
}

function startEdit(sub: Subscription): void {
  editing.value = sub.feed_id
  editCategory.value = sub.category
  editTitle.value = sub.custom_title ?? ''
  editViewMode.value = sub.view_mode || ''
}

async function saveEdit(sub: Subscription): Promise<void> {
  try {
    const nextCat = editCategory.value.trim()
    if (nextCat) {
      const depthCheck = validateCategoryDepth(nextCat)
      if (!depthCheck.valid) {
        message.error(depthCheck.error || '分类层级最多限制 5 级')
        return
      }
    }
    const customTitle = editTitle.value.trim()
    await api.updateSubscription(sub.feed_id, {
      category: nextCat,
      ...(customTitle ? { custom_title: customTitle } : {}),
      view_mode: editViewMode.value,
    })
    sub.category = nextCat
    sub.custom_title = customTitle || null
    sub.view_mode = editViewMode.value
    editing.value = null
    await feeds.refreshAll()
    message.success('已保存修改')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '保存失败')
  }
}

async function remove(sub: Subscription): Promise<void> {
  try {
    await feeds.unsubscribe(sub.feed_id)
    message.success('已取消订阅')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '取消订阅失败')
  }
}

async function refresh(sub: Subscription): Promise<void> {
  try {
    await api.refreshFeed(sub.feed_id)
    message.success('已触发重新抓取')
    await feeds.refreshAll()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '抓取请求失败')
  }
}

async function toggleListed(feed: Feed): Promise<void> {
  try {
    await api.setFeedVisibility(feed.id, { listed: !feed.listed })
    feed.listed = !feed.listed
    message.success(feed.listed ? '已上架至公共目录' : '已从公共目录撤下')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '修改上架状态失败')
  }
}

/* ---------- 分类改名 / 删除 ---------- */

const renameOpen = ref(false)
const renamePath = ref('')
const renameValue = ref('')
const renaming = ref(false)

function startRenameCategory(path: string): void {
  renamePath.value = path
  // 只让用户改最后一段：路径前缀是层级关系，不是名字的一部分
  const segments = path.split('/')
  renameValue.value = segments[segments.length - 1] || path
  renameOpen.value = true
}

async function submitRenameCategory(): Promise<void> {
  const name = renameValue.value.trim()
  if (!name || renaming.value) return
  if (name.includes('/')) {
    message.error('分类名不能包含斜杠，改层级请用「编辑分类」')
    return
  }
  renaming.value = true
  try {
    await api.renameCategory(renamePath.value, name)
    renameOpen.value = false
    await feeds.refreshAll()
    // 选中项跟着改名，否则筛选栏会指向一个已经不存在的分类
    if (selectedCategoryKey.value === renamePath.value) {
      selectedCategoryKey.value = renamePath.value.split('/').slice(0, -1).concat(name).join('/')
    }
    message.success('分类已重命名')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '重命名失败')
  } finally {
    renaming.value = false
  }
}

const deleteOpen = ref(false)
const deletePath = ref('')
const deleteFeedCount = ref(0)
const deleting = ref(false)

function startDeleteCategory(path: string): void {
  deletePath.value = path
  deleteFeedCount.value = (feeds.subscriptions || []).filter((s) =>
    matchesCategoryPrefix((s.category || '').trim(), path),
  ).length
  deleteOpen.value = true
}

async function submitDeleteCategory(): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await api.deleteCategory(deletePath.value)
    deleteOpen.value = false
    if (
      selectedCategoryKey.value === deletePath.value ||
      selectedCategoryKey.value.startsWith(deletePath.value + '/')
    ) {
      selectedCategoryKey.value = '__all__'
    }
    await feeds.refreshAll()
    message.success('分类已删除，订阅源回到上一级')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '删除分类失败')
  } finally {
    deleting.value = false
  }
}

function canMove(sub: Subscription, delta: number): boolean {
  const siblings = siblingsOf(sub)
  const index = siblings.findIndex((item) => item.feed_id === sub.feed_id)
  if (index === -1) return false
  const target = index + delta
  return target >= 0 && target < siblings.length
}

/**
 * 同分类内的兄弟订阅，按现有 position 排。
 *
 * 排序只在分类内部有意义：把源上移一位不该把它挪到另一个分类里去，
 * 所以这里先按分类筛一遍再算相邻关系。
 */
function siblingsOf(sub: Subscription): Subscription[] {
  const own = (sub.category || '').trim()
  return (feeds.subscriptions || [])
    .filter((item) => (item.category || '').trim() === own)
    .sort((a, b) => a.position - b.position || a.feed_id - b.feed_id)
}

async function move(sub: Subscription, delta: number): Promise<void> {
  const siblings = siblingsOf(sub)
  const index = siblings.findIndex((item) => item.feed_id === sub.feed_id)
  if (index === -1) return
  const target = index + delta
  if (target < 0 || target >= siblings.length) return

  const reordered = [...siblings]
  const removed = reordered.splice(index, 1)[0]
  if (!removed) return
  reordered.splice(target, 0, removed)

  // 乐观更新本地顺序，避免点一下等一圈接口才动
  const others = (feeds.subscriptions || []).filter(
    (item) => (item.category || '').trim() !== (sub.category || '').trim(),
  )
  feeds.subscriptions = [
    ...others,
    ...reordered.map((item, i) => ({ ...item, position: i })),
  ]

  try {
    // position 是分类内相对序号：重新编号整组，否则两次移动之后会出现并列值
    await Promise.all(
      reordered.map((item, i) => api.updateSubscription(item.feed_id, { position: i })),
    )
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '排序失败')
    await feeds.refreshAll()
  }
}

function failureLabel(feed: Feed): string {
  if (feed.failure_count <= 0) return ''
  return `连续抓取失败 ${feed.failure_count} 次：${feed.last_error || '无响应'}`
}

/** 未分类是个虚拟分组：拖进来就是把源的 category 清空 */
function onUncategorizedDragOver(event: DragEvent): void {
  if (dragging.value?.kind !== 'feed') return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  treeDrag.hover({ kind: 'category', path: '', zone: 'inside' })
}

function onUncategorizedDrop(event: DragEvent): void {
  if (dragging.value?.kind !== 'feed') return
  event.preventDefault()
  void treeDrag.drop({ kind: 'category', path: '', zone: 'inside' })
}

/** 右侧卡片：源行可拖，也可作为落点（排到它前/后，跟着它的分类走） */
function onCardDragStart(event: DragEvent, sub: Subscription): void {
  treeDrag.start({ kind: 'feed', feedId: sub.feed_id })
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', String(sub.feed_id))
  }
}

function onCardDragOver(event: DragEvent, sub: Subscription): void {
  if (dragging.value?.kind !== 'feed') return
  if (dragging.value.feedId === sub.feed_id) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  treeDrag.hover(cardZoneAt(event, sub))
}

function onCardDrop(event: DragEvent, sub: Subscription): void {
  if (dragging.value?.kind !== 'feed') return
  if (dragging.value.feedId === sub.feed_id) return
  event.preventDefault()
  void treeDrag.drop(cardZoneAt(event, sub))
}

/**
 * 卡片是两行布局（第一行标题、第二行地址），上下半段更容易误判，
 * 所以用 30%/70% 分三段对应的两条边——但源只能排前/后，中间段归到最近的一侧。
 */
function cardZoneAt(event: DragEvent, sub: Subscription): DropTarget {
  const element = event.currentTarget as HTMLElement
  const rect = element.getBoundingClientRect()
  const ratio = rect.height > 0 ? (event.clientY - rect.top) / rect.height : 0.5
  return {
    kind: 'feed',
    feedId: sub.feed_id,
    zone: ratio < 0.5 ? 'before' : 'after',
  }
}

/** 卡片列表底色区域：拖到空白处表示「放进当前选中的分类」 */
function onBoardDragOver(event: DragEvent): void {
  if (!dragging.value) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
}

function onBoardDrop(event: DragEvent): void {
  if (!dragging.value || dragging.value.kind !== 'feed') return
  if (selectedCategoryKey.value === '__all__' || selectedCategoryKey.value === '__uncategorized__') return
  event.preventDefault()
  void treeDrag.drop({ kind: 'category', path: selectedCategoryKey.value, zone: 'inside' })
}
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <!-- 全站统一标准化标题栏 -->
    <PageHeader
      title="订阅源管理"
      subtitle="管理个人频道分类与公共推荐订阅"
      :icon="AppstoreOutlined"
      :badge="tab === 'mine' ? (feeds.subscriptions?.length || 0) : ''"
    >
      <template #actions>
        <!-- 分段切换器 -->
        <div class="flex items-center gap-1 p-0.5 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]">
          <button
            class="px-3.5 py-1.5 rounded-lg text-xs font-semibold spring-transition cursor-pointer"
            :class="tab === 'mine' ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs font-bold' : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] font-medium'"
            @click="switchTab('mine')"
          >
            我的订阅 ({{ feeds.subscriptions?.length || 0 }})
          </button>
          <button
            class="px-3.5 py-1.5 rounded-lg text-xs font-semibold spring-transition cursor-pointer"
            :class="tab === 'catalog' ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs font-bold' : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] font-medium'"
            @click="switchTab('catalog')"
          >
            公共发现目录
          </button>
        </div>
      </template>
    </PageHeader>

    <!-- 主工作台：边缘贴合统一水平双栏布局 -->
    <div class="min-h-0 flex-1 flex flex-col md:flex-row overflow-hidden bg-[var(--bg-surface)]">
      <!-- 左侧：统一标准规格导航侧栏 aside -->
      <aside class="w-full md:w-64 lg:w-72 shrink-0 border-b md:border-b-0 md:border-r border-[var(--border-subtle)] bg-[var(--bg-surface-raised)]/70 backdrop-blur-md flex flex-col min-h-0 select-none">
        <!-- 统一标准侧栏头 (h-12, px-4, border-b) -->
        <div class="h-12 px-4 border-b border-[var(--border-subtle)] flex items-center justify-between shrink-0">
          <div class="flex items-center gap-2 text-xs font-bold text-[var(--text-primary)]">
            <FolderOutlined class="text-[var(--primary-color)] text-sm" />
            <span>订阅源分类</span>
          </div>
          <span class="text-[11px] text-[var(--text-muted)] font-medium">{{ subTree.tree.length }} 个主分类</span>
        </div>

        <div class="flex-1 overflow-y-auto p-2.5 space-y-1">
          <!-- 全部订阅源条目 -->
          <button
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="
              tab === 'mine' && selectedCategoryKey === '__all__'
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border-transparent'
            "
            @click="switchTab('mine'); selectCategory('__all__')"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <AppstoreOutlined class="text-sm shrink-0" />
              <span class="truncate">全部订阅源</span>
            </div>
            <div class="flex items-center gap-1.5 shrink-0 text-[11px]">
              <span class="text-[var(--text-muted)]">{{ feeds.subscriptions?.length || 0 }} 个源</span>
              <span
                v-if="totalUnreadCount > 0"
                class="font-mono font-semibold px-1.5 py-0.2 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)]"
              >
                {{ totalUnreadCount }} 未读
              </span>
            </div>
          </button>

          <!-- 公共发现目录条目 -->
          <button
            type="button"
            class="w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="
              tab === 'catalog'
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border-transparent'
            "
            @click="switchTab('catalog')"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <CompassOutlined class="text-sm shrink-0" />
              <span class="truncate">公共发现目录</span>
            </div>
            <span class="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)]">
              发现
            </span>
          </button>

          <!-- 各分类项标题 -->
          <div class="pt-3 pb-1 px-2 text-[10px] font-semibold text-[var(--text-muted)] uppercase tracking-wider">
            多级分类目录 (最多 5 级)
          </div>

          <!-- 递归多级树节点 -->
          <SubCategoryTreeItem
            v-for="node in subTree.tree"
            :key="node.fullPath"
            :node="node"
            :selected-key="tab === 'mine' ? selectedCategoryKey : ''"
            :expanded-keys="categoryTreeExpanded"
            :dragging="dragging"
            :hint="dragHint"
            @select="(k) => { switchTab('mine'); selectCategory(k); }"
            @toggle="toggleCategoryExpand"
            @rename="startRenameCategory"
            @remove="startDeleteCategory"
            @dragstart="treeDrag.start"
            @dragend="treeDrag.end"
            @drop="treeDrag.drop"
            @hover="treeDrag.hover"
          />

          <!-- 未分类分组：拖进来表示取消归类 -->
          <button
            v-if="subTree.uncategorized.length > 0"
            type="button"
            class="relative w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold spring-transition cursor-pointer text-left select-none border-l-3"
            :class="[
              tab === 'mine' && selectedCategoryKey === '__uncategorized__'
                ? 'bg-[color-mix(in_srgb,var(--primary-color)_12%,transparent)] text-[var(--primary-color)] font-bold shadow-2xs border-[var(--primary-color)]'
                : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)] border-transparent',
              dragging ? 'ring-2 ring-[var(--primary-color)]/40' : '',
              dragHint?.kind === 'category' && dragHint.path === '' ? 'ring-2 ring-[var(--primary-color)]/60' : '',
            ]"
            data-testid="tree-uncategorized"
            @click="switchTab('mine'); selectCategory('__uncategorized__')"
            @dragover="onUncategorizedDragOver"
            @drop="onUncategorizedDrop"
          >
            <div class="flex items-center gap-2.5 truncate min-w-0">
              <FolderOutlined class="text-sm shrink-0 opacity-70" />
              <span class="truncate">未分类 / 默认分组</span>
            </div>
            <div class="flex items-center gap-1.5 shrink-0 text-[11px]">
              <span class="text-[var(--text-muted)]">{{ subTree.uncategorized.length }} 个源</span>
            </div>
          </button>
        </div>
      </aside>

      <!-- 右侧：全高独立垂直滚动内容区，限制居中 max-w-4xl 规范卡片 -->
      <main class="flex-1 min-w-0 h-full overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable] bg-[var(--bg-surface)]">
        <div class="max-w-4xl mx-auto space-y-6">
          <!-- 1. 我的订阅 TAB -->
          <template v-if="tab === 'mine'">
            <!-- 快速添加卡片 (自动预选当前选中的分类) -->
            <section class="glass-card rounded-2xl p-6 space-y-4 bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] shadow-xs">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <PlusOutlined />
                  </div>
                  <div>
                    <h3 class="text-xs font-bold text-[var(--text-primary)]">添加新订阅源</h3>
                    <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
                      输入 RSS / Atom / JSONFeed 协议地址并可自由指定多级分类路径
                      <span v-if="selectedCategoryKey !== '__all__' && selectedCategoryKey !== '__uncategorized__'" class="text-[var(--primary-color)] font-medium">
                        (当前将预填至「{{ activeDisplayName }}」)
                      </span>
                    </p>
                  </div>
                </div>
              </div>

              <form class="flex flex-wrap md:flex-nowrap gap-2.5 pt-1" @submit.prevent="add">
                <input
                  v-model="url"
                  type="text"
                  placeholder="https://example.com/feed.xml"
                  class="min-w-0 flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3.5 py-2 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
                  data-testid="add-url"
                />
                <CategoryPicker
                  v-model="category"
                  :suggestions="categorySuggestions"
                  wrap-class="w-full md:w-44 shrink-0"
                  input-class="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3.5 py-2 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
                  testid="add-category"
                />
                <button
                  type="submit"
                  class="shrink-0 rounded-xl bg-[var(--primary-color)] px-4 py-2 text-xs font-bold text-white shadow-xs hover:opacity-95 active:scale-95 disabled:opacity-40 spring-transition flex items-center gap-1.5 cursor-pointer"
                  :disabled="adding || !url.trim()"
                  data-testid="add-submit"
                >
                  <ReloadOutlined v-if="adding" class="animate-spin" />
                  <PlusOutlined v-else />
                  <span>{{ adding ? '校验中…' : '即刻添加' }}</span>
                </button>
              </form>
              <p v-if="addError" class="text-xs text-rose-500 pt-0.5">
                {{ addError }}
              </p>
              <div v-if="addBlockedByPolicy" class="pt-0.5 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  class="rounded-lg border border-[var(--primary-color)]/30 bg-[var(--primary-color)]/10 px-2.5 py-1 text-[11px] font-bold text-[var(--primary-color)] hover:bg-[var(--primary-color)]/15 active:scale-95 spring-transition cursor-pointer"
                  data-testid="goto-private-toggle"
                  @click="openPrivateToggle"
                >
                  去打开「允许订阅内网与自建源」
                </button>
                <span v-if="!session.isAdmin" class="text-[11px] text-[var(--text-muted)]">
                  这一项只有管理员能改
                </span>
              </div>

              <!-- 添加失败后的兜底：贴的可能是首页，把背后找到的源列出来让用户挑 -->
              <div v-if="discovering || candidates.length > 0" class="pt-2 space-y-2">
                <div v-if="discovering" class="flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
                  <ReloadOutlined class="animate-spin" />
                  <span>正在这个地址下寻找订阅源…</span>
                </div>
                <template v-else>
                  <p class="text-[11px] font-medium text-[var(--text-secondary)]">
                    发现 {{ candidates.length }} 个可用的源，点击直接订阅：
                  </p>
                  <ul class="space-y-1.5">
                    <li
                      v-for="item in candidates"
                      :key="item.url"
                      class="flex items-center gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3 py-2 spring-transition hover:border-[var(--primary-color)]/40"
                      :data-testid="`discovered-${item.via}`"
                    >
                      <div class="min-w-0 flex-1">
                        <p class="truncate text-xs font-medium text-[var(--text-primary)]">
                          {{ item.title }}
                        </p>
                        <p class="truncate text-[11px] text-[var(--text-muted)]">{{ item.url }}</p>
                      </div>
                      <span class="shrink-0 rounded-md bg-[var(--bg-surface-raised)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                        {{ item.entry_count }} 条
                      </span>
                      <button
                        type="button"
                        class="shrink-0 rounded-lg bg-[var(--primary-color)] px-2.5 py-1 text-[11px] font-bold text-white hover:opacity-95 active:scale-95 spring-transition cursor-pointer"
                        @click="subscribeCandidate(item)"
                      >
                        订阅
                      </button>
                    </li>
                  </ul>
                </template>
              </div>
            </section>

            <!-- 当前分类订阅源卡片列表容器 -->
            <section class="glass-card rounded-2xl p-6 space-y-5 bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] shadow-xs">
              <!-- 当前分类标题栏与快捷操作 -->
              <div class="flex items-center justify-between pb-4 border-b border-[var(--border-subtle)]">
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <h2 class="text-sm font-bold text-[var(--text-primary)] truncate">
                      {{ activeDisplayName }}
                    </h2>
                    <span class="text-xs text-[var(--text-muted)] bg-[var(--bg-surface-sunken)] px-2 py-0.5 rounded-full border border-[var(--border-subtle)]">
                      {{ activeSubs.length }} 个源
                    </span>
                    <span
                      v-if="activeUnreadCount > 0"
                      class="text-xs font-mono font-semibold text-[var(--primary-color)] bg-[var(--primary-color)]/10 px-2 py-0.5 rounded-full"
                    >
                      {{ activeUnreadCount }} 未读
                    </span>
                  </div>
                  <p class="text-xs text-[var(--text-muted)] mt-1">
                    {{ selectedCategoryKey === '__all__' ? '展示全部已订阅的 RSS / Atom 频道源' : `当前分类「${activeDisplayName}」下的订阅频道与参数` }}
                  </p>
                </div>

                <div class="flex items-center gap-2 shrink-0">
                  <a-tooltip :title="selectedCategoryKey === '__all__' ? '浏览全部文章' : `在阅读器中浏览「${activeDisplayName}」文章`">
                    <button
                      type="button"
                      class="flex items-center gap-1.5 text-xs text-white bg-[var(--primary-color)] hover:opacity-90 px-3.5 py-1.5 rounded-xl shadow-xs transition-opacity cursor-pointer font-medium"
                      @click="openCategoryReading(selectedCategoryKey === '__all__' ? '' : selectedCategoryKey)"
                    >
                      <ReadOutlined />
                      <span>浏览分类文章</span>
                    </button>
                  </a-tooltip>
                </div>
              </div>

              <!-- 具体订阅源列表 -->
              <div v-if="activeSubs.length === 0" class="rounded-xl p-10 text-center text-xs text-[var(--text-muted)] space-y-2 border border-dashed border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]/40">
                <CompassOutlined class="text-3xl text-[var(--text-muted)]" />
                <p>该分类下暂无订阅源。</p>
                <p class="text-[11px]">可通过上方快速添加，或将其他分类下的订阅源编辑移动至此。</p>
              </div>

              <div v-else class="space-y-3" @dragover="onBoardDragOver" @drop="onBoardDrop">
                <div
                  v-for="sub in activeSubs"
                  :key="sub.feed_id"
                  class="relative rounded-xl p-4 bg-[var(--bg-surface)] border border-[var(--border-subtle)] shadow-2xs hover:border-[var(--primary-color)]/40 hover:shadow-xs spring-transition duration-200"
                  :class="[
                    dragging?.kind === 'feed' && dragging.feedId === sub.feed_id ? 'opacity-40' : '',
                    dragHint?.kind === 'feed' && dragHint.feedId === sub.feed_id
                      ? 'ring-2 ring-[var(--primary-color)]/45'
                      : '',
                  ]"
                  :data-testid="`sub-card-${sub.feed_id}`"
                  @dragover="onCardDragOver($event, sub)"
                  @drop.stop="onCardDrop($event, sub)"
                >
                  <span
                    v-if="dragHint?.kind === 'feed' && dragHint.feedId === sub.feed_id"
                    class="pointer-events-none absolute inset-x-3 h-[2px] rounded-full bg-[var(--primary-color)]"
                    :class="dragHint.zone === 'after' ? 'bottom-0' : 'top-0'"
                  />
                  <div class="flex flex-col gap-3 sm:flex-row sm:items-center">
                    <div class="min-w-0 sm:flex-1">
                      <div class="flex items-center gap-2">
                        <!-- 拖动整张卡片：卡片本身够大，把手反而是多余的一步 -->
                        <span
                          draggable="true"
                          class="shrink-0 cursor-grab text-[var(--text-muted)] hover:text-[var(--primary-color)] active:cursor-grabbing"
                          title="拖动调整顺序或换分类"
                          :aria-label="`拖动 ${sub.custom_title || sub.feed.title}`"
                          @dragstart.stop="onCardDragStart($event, sub)"
                          @dragend.stop="treeDrag.end"
                        >
                          <HolderOutlined class="text-xs" />
                        </span>
                        <FeedFavicon :image-url="sub.feed.image_url" :title="sub.custom_title || sub.feed.title" :size="16" />
                        <a-tooltip title="点击直接浏览该源文章">
                          <h3
                            class="truncate text-xs font-semibold text-[var(--text-primary)] hover:text-[var(--primary-color)] transition-colors cursor-pointer"
                            @click="openReading(sub)"
                          >
                            {{ sub.custom_title || sub.feed.title }}
                          </h3>
                        </a-tooltip>
                        <a-tag v-if="sub.category" class="rounded-full text-[10px] px-2 py-0 border-0 bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-medium">
                          {{ sub.category }}
                        </a-tag>
                        <a-tag
                          v-if="viewModeLabel(sub.view_mode)"
                          class="rounded-full text-[10px] px-2 py-0 border-0 bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] font-medium"
                          data-testid="subscription-view-mode"
                        >
                          {{ viewModeLabel(sub.view_mode) }}
                        </a-tag>
                      </div>
                      <p class="truncate text-[11px] font-mono text-[var(--text-muted)] mt-1">
                        {{ sub.feed.url }}
                      </p>
                    </div>

                    <div class="flex items-center gap-2.5 shrink-0">
                      <span class="text-xs font-mono font-semibold text-[var(--primary-color)] bg-[var(--primary-color)]/10 px-2.5 py-0.5 rounded-full border border-[var(--primary-color)]/20">
                        {{ sub.unread_count }} 未读
                      </span>

                      <!-- 排序与管理操作 -->
                      <div class="flex items-center gap-1 border-l border-[var(--border-subtle)] pl-2">
                        <a-tooltip title="上移排序">
                          <button
                            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] disabled:opacity-20 transition-colors cursor-pointer"
                            :disabled="!canMove(sub, -1)"
                            aria-label="上移排序"
                            @click="move(sub, -1)"
                          >
                            <ArrowUpOutlined />
                          </button>
                        </a-tooltip>
                        <a-tooltip title="下移排序">
                          <button
                            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] disabled:opacity-20 transition-colors cursor-pointer"
                            :disabled="!canMove(sub, 1)"
                            aria-label="下移排序"
                            @click="move(sub, 1)"
                          >
                            <ArrowDownOutlined />
                          </button>
                        </a-tooltip>
                        <a-tooltip title="浏览该源文章">
                          <button
                            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)] transition-colors cursor-pointer"
                            aria-label="浏览该源文章"
                            @click="openReading(sub)"
                          >
                            <ReadOutlined />
                          </button>
                        </a-tooltip>
                        <a-tooltip title="立即重新抓取">
                          <button
                            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)] transition-colors cursor-pointer"
                            aria-label="立即重新抓取"
                            @click="refresh(sub)"
                          >
                            <ReloadOutlined />
                          </button>
                        </a-tooltip>
                        <a-tooltip title="编辑分类或备注">
                          <button
                            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)] transition-colors cursor-pointer"
                            aria-label="编辑分类或备注"
                            @click="startEdit(sub)"
                          >
                            <EditOutlined />
                          </button>
                        </a-tooltip>
                        <a-popconfirm
                          title="确定要取消订阅该源吗？"
                          ok-text="确认退订"
                          cancel-text="取消"
                          @confirm="remove(sub)"
                        >
                          <a-tooltip title="取消订阅">
                            <button
                              class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-rose-500 hover:bg-rose-500/10 transition-colors cursor-pointer"
                              aria-label="取消订阅"
                            >
                              <DeleteOutlined />
                            </button>
                          </a-tooltip>
                        </a-popconfirm>
                      </div>
                    </div>
                  </div>

                  <!-- 抓取异常警告条 -->
                  <div v-if="failureLabel(sub.feed)" class="mt-2.5 flex items-center gap-1.5 rounded-xl bg-amber-500/10 border border-amber-500/20 px-3 py-1.5 text-[11px] text-amber-500">
                    <ExclamationCircleOutlined />
                    <span>{{ failureLabel(sub.feed) }}</span>
                  </div>

                  <!-- 内联行编辑表单 -->
                  <form
                    v-if="editing === sub.feed_id"
                    class="mt-3 pt-3 border-t border-[var(--border-subtle)] flex gap-2 items-center"
                    @submit.prevent="saveEdit(sub)"
                  >
                    <CategoryPicker
                      v-model="editCategory"
                      :suggestions="categorySuggestions"
                      placeholder="修改分类"
                      wrap-class="w-32 shrink-0"
                      input-class="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3 py-1.5 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
                      testid="edit-category"
                    />
                    <input
                      v-model="editTitle"
                      placeholder="自定义备注标题"
                      class="min-w-0 flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3 py-1.5 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
                    />
                    <select
                      v-model="editViewMode"
                      class="w-24 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-2 py-1.5 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition cursor-pointer"
                      data-testid="edit-view-mode"
                    >
                      <option value="">跟随全局</option>
                      <option value="rendered">纯正文</option>
                      <option value="webpage">原网页</option>
                    </select>
                    <button
                      type="submit"
                      class="rounded-xl bg-[var(--primary-color)] px-3 py-1.5 text-xs text-white shadow-xs hover:opacity-90 cursor-pointer"
                    >
                      保存
                    </button>
                    <button
                      type="button"
                      class="rounded-xl border border-[var(--border-subtle)] px-3 py-1.5 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                      @click="editing = null"
                    >
                      取消
                    </button>
                  </form>
                </div>
              </div>
            </section>
          </template>

          <!-- 2. 公共发现目录 TAB -->
          <template v-else>
            <!-- 搜索发现控制卡片 -->
            <section class="glass-card rounded-2xl p-6 space-y-4 bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] shadow-xs">
              <div class="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div class="flex items-center gap-2.5">
                  <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-sm shrink-0 border border-[var(--primary-color)]/20 shadow-2xs">
                    <CompassOutlined />
                  </div>
                  <div>
                    <h3 class="text-xs font-bold text-[var(--text-primary)]">探索公共订阅源</h3>
                    <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
                      按标题、地址或关键词检索精选收录的公开频道
                    </p>
                  </div>
                </div>
              </div>

              <div class="flex gap-2">
                <input
                  v-model="catalogQuery"
                  placeholder="按标题、地址或关键词探索订阅源…"
                  class="min-w-0 flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3.5 py-2 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
                  data-testid="catalog-query"
                  @keydown.enter.prevent="loadCatalog"
                />
                <button
                  class="shrink-0 rounded-xl bg-[var(--primary-color)] px-4 py-2 text-xs font-semibold text-white shadow-xs hover:opacity-95 active:scale-95 spring-transition flex items-center gap-1.5 cursor-pointer"
                  @click="loadCatalog"
                >
                  <SearchOutlined />
                  <span>搜索发现</span>
                </button>
              </div>

              <p v-if="catalogError" class="text-xs text-rose-500">{{ catalogError }}</p>
            </section>

            <!-- 目录列表卡片 -->
            <section class="glass-card rounded-2xl p-6 space-y-4 bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] shadow-xs">
              <div v-if="catalogLoading" class="py-12 text-center text-xs text-[var(--text-muted)] flex items-center justify-center gap-2">
                <ReloadOutlined class="animate-spin text-[var(--primary-color)]" />
                <span>正在检索公共订阅目录…</span>
              </div>

              <div v-else-if="catalog.length === 0" class="rounded-xl p-12 text-center text-xs text-[var(--text-muted)] space-y-2 border border-dashed border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)]/40">
                <CompassOutlined class="text-3xl text-[var(--text-muted)]" />
                <p>公共目录暂未收录更多公开订阅源。</p>
                <p class="text-[11px]">管理员添加的公开源将在此展示。</p>
              </div>

              <div v-else class="space-y-3">
                <div
                  v-for="item in catalog"
                  :key="item.feed.id"
                  class="rounded-xl p-4 bg-[var(--bg-surface)] border border-[var(--border-subtle)] flex items-center justify-between gap-4 shadow-2xs hover:border-[var(--primary-color)]/40 hover:shadow-xs spring-transition"
                >
                  <div class="min-w-0 flex-1">
                    <h3 class="truncate text-xs font-semibold text-[var(--text-primary)]">
                      {{ item.feed.title }}
                    </h3>
                    <p class="truncate text-[11px] font-mono text-[var(--text-muted)] mt-0.5">
                      {{ item.feed.url }}
                    </p>
                  </div>

                  <div class="flex items-center gap-2 shrink-0">
                    <button
                      v-if="!item.subscribed"
                      class="rounded-xl bg-[var(--primary-color)] px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs hover:opacity-95 active:scale-95 spring-transition flex items-center gap-1 cursor-pointer"
                      @click="subscribeCatalog(item)"
                    >
                      <PlusOutlined />
                      <span>一键订阅</span>
                    </button>
                    <span v-else class="inline-flex items-center gap-1 text-xs text-[var(--primary-color)] font-semibold px-2.5 py-1 rounded-lg bg-[var(--primary-color)]/10 border border-[var(--primary-color)]/20">
                      <CheckCircleOutlined />
                      <span>已在订阅中</span>
                    </span>

                    <button
                      v-if="session.isAdmin"
                      class="rounded-xl border border-[var(--border-subtle)] px-2.5 py-1 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-raised)] spring-transition cursor-pointer"
                      @click="toggleListed(item.feed)"
                    >
                      {{ item.feed.listed ? '下架' : '上架' }}
                    </button>
                  </div>
                </div>
              </div>
            </section>
          </template>
        </div>
      </main>
    </div>

    <!-- 分类重命名 -->
    <a-modal
      v-model:open="renameOpen"
      title="重命名分类"
      :confirm-loading="renaming"
      ok-text="保存"
      cancel-text="取消"
      @ok="submitRenameCategory"
    >
      <div class="py-2 space-y-3 text-xs">
        <p class="text-[var(--text-muted)]">
          「{{ renamePath }}」下的子分类会一起改名，订阅源不会变动。
        </p>
        <input
          v-model="renameValue"
          class="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)]"
          placeholder="分类名"
          data-testid="rename-category-input"
          @keyup.enter="submitRenameCategory"
        />
      </div>
    </a-modal>

    <!-- 分类删除 -->
    <a-modal
      v-model:open="deleteOpen"
      title="删除分类"
      :confirm-loading="deleting"
      ok-text="删除分类"
      cancel-text="取消"
      @ok="submitDeleteCategory"
    >
      <div class="py-2 space-y-3 text-xs">
        <p class="text-[var(--text-primary)]">
          确定删除分类「{{ deletePath }}」？
        </p>
        <p class="text-[var(--text-muted)]">
          该分类下的 <strong>{{ deleteFeedCount }}</strong> 个订阅源会移动到上一级分类，
          不会退订，文章也不受影响。
        </p>
      </div>
    </a-modal>
  </div>
</template>
