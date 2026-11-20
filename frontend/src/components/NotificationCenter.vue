<script setup lang="ts">
/**
 * 应用内通知中心。
 *
 * 只收「没人主动触发、却影响到了你」的事件：源连续抓取失败、恢复、
 * 定期清理。用户自己的操作有即时反馈，不进这里，否则真正的坏消息会被淹没。
 *
 * 未读数独立轮询而不是塞进 /api/changes：两者节奏不同，通知是低频事件，
 * 每 30 秒查一个 count 足够，没必要跟着文章变更的 5 秒节拍走。
 *
 * 面板自绘而不是 a-popover：通知要「点条目 → 跳转 → 立刻收起」，
 * 自绘能精确控制关闭时机，也不必和浮层库的动画时长赛跑。
 *
 * 面板必须 Teleport 到 body 并用 fixed 定位。侧栏 aside 带 overflow-hidden，
 * 面板留在侧栏里只会露出左侧一条（实测右边缘溢出 242px）；而且侧栏最窄可拖到
 * 200px，320px 宽的面板无论左对齐还是右对齐都放不下。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, type CSSProperties } from 'vue'
import { useRouter } from 'vue-router'
import { BellOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'

import { api, type NotificationItem } from '@/api'

const router = useRouter()

const POLL_INTERVAL_MS = 30_000
const PANEL_WIDTH = 320
const VIEWPORT_MARGIN = 12

const open = ref(false)
const items = ref<NotificationItem[]>([])
const unread = ref(0)
const loading = ref(false)
const nextCursor = ref<number | null>(null)
const failed = ref(false)
const root = ref<HTMLElement | null>(null)
const triggerEl = ref<HTMLButtonElement | null>(null)
const panelEl = ref<HTMLElement | null>(null)
const panelStyle = ref<CSSProperties>({})

let timer: number | null = null

const hasUnread = computed(() => unread.value > 0)
const badgeText = computed(() => (unread.value > 99 ? '99+' : String(unread.value)))

async function refreshUnread(): Promise<void> {
  try {
    const result = await api.notificationUnread()
    unread.value = result.unread
    failed.value = false
  } catch {
    // 通知只是辅助信息，拿不到不该在界面上报错打扰人
    failed.value = true
  }
}

async function loadList(cursor?: number): Promise<void> {
  loading.value = true
  try {
    const result = await api.notifications({
      limit: 20,
      ...(cursor === undefined ? {} : { cursor }),
    })
    items.value = cursor === undefined ? result.items : [...items.value, ...result.items]
    nextCursor.value = result.next_cursor
    unread.value = result.unread
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

async function loadMore(): Promise<void> {
  if (nextCursor.value === null || loading.value) return
  await loadList(nextCursor.value)
}

/**
 * 面板 Teleport 到 body 后与触发器不再有几何关系，位置得自己算。
 * 优先向上展开（按钮在左下角），上方空间不足就翻到下方，并把可用高度
 * 传给面板，让列表自己滚动，避免超出视口顶部。
 */
function placePanel(): void {
  const trigger = triggerEl.value
  if (!trigger) return
  const rect = trigger.getBoundingClientRect()
  const gap = 8
  const above = rect.top - gap - VIEWPORT_MARGIN
  const below = window.innerHeight - rect.bottom - gap - VIEWPORT_MARGIN

  const style: CSSProperties = { width: `${PANEL_WIDTH}px` }
  if (above >= 240 || above >= below) {
    // 只给 bottom，不能同时留 top：两者都在时固定定位元素会被拉伸到整个高度
    style.bottom = `${Math.round(window.innerHeight - rect.top + gap)}px`
    style.maxHeight = `${Math.round(Math.max(160, above))}px`
  } else {
    style.top = `${Math.round(rect.bottom + gap)}px`
    style.maxHeight = `${Math.round(Math.max(160, below))}px`
  }

  // 左边缘对齐触发器，右边超出视口就整体左移，仍留 12px 边距
  let left = rect.left
  if (left + PANEL_WIDTH > window.innerWidth - VIEWPORT_MARGIN) {
    left = window.innerWidth - VIEWPORT_MARGIN - PANEL_WIDTH
  }
  if (left < VIEWPORT_MARGIN) left = VIEWPORT_MARGIN
  style.left = `${Math.round(left)}px`

  panelStyle.value = style
}

async function toggle(): Promise<void> {
  open.value = !open.value
  if (!open.value) return
  placePanel()
  await loadList()
  await nextTick()
  placePanel()
}

function close(): void {
  open.value = false
}

async function markAllRead(): Promise<void> {
  if (!hasUnread.value) return
  try {
    const result = await api.markNotificationsRead()
    unread.value = result.unread
    items.value = items.value.map((item) => ({ ...item, read: true }))
  } catch {
    message.error('标记已读失败')
  }
}

async function clearAll(): Promise<void> {
  if (items.value.length === 0) return
  try {
    await api.clearNotifications()
    items.value = []
    nextCursor.value = null
    unread.value = 0
  } catch {
    message.error('清空失败')
  }
}

async function openEntry(entry: NotificationItem): Promise<void> {
  close()
  if (!entry.read) {
    try {
      const result = await api.markNotificationsRead([entry.id])
      unread.value = result.unread
      const target = items.value.find((item) => item.id === entry.id)
      if (target) target.read = true
    } catch {
      // 跳转不该被标记已读的失败挡住
    }
  }
  if (entry.link) await router.push(entry.link)
}

function levelClass(entry: NotificationItem): string {
  if (entry.level === 'error') return 'bg-rose-500'
  if (entry.level === 'warning') return 'bg-amber-500'
  return 'bg-[var(--primary-color)]'
}

function formatTime(value: string): string {
  const moment = new Date(value)
  if (Number.isNaN(moment.getTime())) return ''
  const diff = Date.now() - moment.getTime()
  const minute = 60_000
  if (diff < minute) return '刚刚'
  if (diff < 60 * minute) return `${Math.floor(diff / minute)} 分钟前`
  if (diff < 24 * 60 * minute) return `${Math.floor(diff / (60 * minute))} 小时前`
  const month = String(moment.getMonth() + 1).padStart(2, '0')
  const day = String(moment.getDate()).padStart(2, '0')
  return `${month}-${day}`
}

function onDocumentPointerDown(event: MouseEvent): void {
  if (!open.value) return
  const target = event.target as Node
  if (root.value?.contains(target) || panelEl.value?.contains(target)) return
  close()
}

function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && open.value) close()
}

/** 侧栏宽度、窗口大小变化时触发器会移动，面板得跟着重新定位 */
function onViewportChange(): void {
  if (open.value) placePanel()
}

onMounted(() => {
  void refreshUnread()
  timer = window.setInterval(() => void refreshUnread(), POLL_INTERVAL_MS)
  document.addEventListener('mousedown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('resize', onViewportChange)
  window.addEventListener('scroll', onViewportChange, true)
})

onBeforeUnmount(() => {
  if (timer !== null) window.clearInterval(timer)
  document.removeEventListener('mousedown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('resize', onViewportChange)
  window.removeEventListener('scroll', onViewportChange, true)
})
</script>

<template>
  <div ref="root" class="relative h-full">
    <button
      ref="triggerEl"
      type="button"
      class="flex h-full w-full flex-col items-center justify-center gap-0.5 rounded-xl px-1 text-xs font-medium border spring-transition cursor-pointer select-none"
      :class="
        hasUnread || open
          ? 'border-[var(--primary-color)]/40 bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold shadow-xs'
          : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 hover:bg-[var(--primary-color)]/5'
      "
      aria-label="通知"
      data-testid="notification-trigger"
      @click="toggle"
    >
      <span class="relative flex shrink-0">
        <BellOutlined class="text-xs" />
        <span
          v-if="hasUnread"
          class="absolute -right-2 -top-1.5 rounded-full bg-rose-500 px-1 text-[9px] font-bold leading-tight text-white"
          data-testid="notification-badge"
        >
          {{ badgeText }}
        </span>
      </span>
      <span class="whitespace-nowrap">通知</span>
    </button>

    <Teleport to="body">
      <Transition name="notification-pop">
        <div
          v-if="open"
          ref="panelEl"
          class="fixed z-[1100] flex flex-col rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-2 shadow-xl"
          :style="panelStyle"
          data-testid="notification-panel"
        >
          <div class="flex shrink-0 items-center justify-between px-1 pb-2">
            <span class="text-sm font-bold text-[var(--text-primary)]">通知</span>
            <div class="flex items-center gap-2 text-[11px]">
              <button
                v-if="hasUnread"
                class="cursor-pointer font-medium text-[var(--primary-color)] hover:underline"
                data-testid="notification-mark-read"
                @click="markAllRead"
              >
                全部已读
              </button>
              <button
                v-if="items.length > 0"
                class="cursor-pointer font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                data-testid="notification-clear"
                @click="clearAll"
              >
                清空
              </button>
            </div>
          </div>

          <div v-if="failed" class="px-1 py-6 text-center text-xs text-[var(--text-muted)]">
            通知暂时读不到，稍后会自动重试
          </div>

          <div
            v-else-if="items.length === 0"
            class="px-1 py-8 text-center text-xs text-[var(--text-muted)]"
            data-testid="notification-empty"
          >
            <BellOutlined class="mb-2 text-lg opacity-40" />
            <div>还没有通知。源抓取失败或定期清理时，这里会告诉你。</div>
          </div>

          <div v-else class="min-h-0 flex-1 space-y-1 overflow-y-auto">
            <button
              v-for="entry in items"
              :key="entry.id"
              class="flex w-full gap-2 rounded-xl px-2.5 py-2 text-left spring-transition cursor-pointer"
              :class="
                entry.read
                  ? 'hover:bg-[var(--bg-surface-sunken)]'
                  : 'bg-[var(--bg-surface-sunken)] hover:bg-[var(--primary-color)]/5'
              "
              :data-testid="`notification-${entry.id}`"
              @click="openEntry(entry)"
            >
              <span
                class="mt-1.5 size-1.5 shrink-0 rounded-full"
                :class="entry.read ? 'bg-transparent' : levelClass(entry)"
              />
              <span class="min-w-0 flex-1">
                <span class="flex items-baseline justify-between gap-2">
                  <span
                    class="truncate text-xs"
                    :class="entry.read ? 'font-medium text-[var(--text-secondary)]' : 'font-semibold text-[var(--text-primary)]'"
                  >
                    {{ entry.title }}
                  </span>
                  <span class="shrink-0 text-[10px] text-[var(--text-muted)]">
                    {{ formatTime(entry.created_at) }}
                  </span>
                </span>
                <span
                  v-if="entry.detail"
                  class="mt-0.5 block line-clamp-2 text-[11px] leading-snug text-[var(--text-muted)]"
                >
                  {{ entry.detail }}
                </span>
              </span>
            </button>

            <button
              v-if="nextCursor !== null"
              class="w-full cursor-pointer rounded-xl py-2 text-center text-[11px] text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)]"
              :disabled="loading"
              data-testid="notification-more"
              @click="loadMore"
            >
              {{ loading ? '加载中…' : '加载更早的通知' }}
            </button>
          </div>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<style scoped>
.notification-pop-enter-active,
.notification-pop-leave-active {
  transition:
    opacity 0.15s ease,
    transform 0.15s cubic-bezier(0.2, 0.9, 0.3, 1);
}

.notification-pop-enter-from,
.notification-pop-leave-to {
  opacity: 0;
  transform: translateY(4px) scale(0.98);
}
</style>
