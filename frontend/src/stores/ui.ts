/**
 * 布局状态：侧栏折叠、宽度、移动端抽屉。
 *
 * 宽度只写 localStorage，不进后端——它是"这台设备的这个浏览器"的偏好，
 * 换设备不该同步过去。
 *
 * 存的是「用户想要多宽」，不是「现在实际多宽」。窗口变窄时三栏按预算收缩，
 * 但用户的选择留着，窗口放大回去会原样恢复——否则缩小一次窗口，
 * 拖了半天调好的比例就永久没了。
 */

import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

const KEY = 'airss.layout.v1'

interface Persisted {
  leftCollapsed: boolean
  rightCollapsed: boolean
  leftWidth: number
  listWidth: number
  rightWidth: number
}

/** 三栏各自的取值范围：不管窗口多大，单栏都不会超出这个区间 */
export const LEFT_MIN = 200
export const LEFT_MAX = 420
export const LIST_MIN = 320
export const LIST_MAX = 720
export const RIGHT_MIN = 320
export const RIGHT_MAX = 640

/**
 * 正文列的保底线。
 *
 * 三栏各有自己的上限，但上限之和可能超过窗口宽度：1600px 下左 420 + 右 640
 * 之后，列表再要 589 就只剩下 220 给正文，字会挤成一列。所以除了单栏范围，
 * 还要有一条全局预算：任何时刻三栏 + 正文保底线都必须塞得进窗口。
 */
export const READER_MIN = 420
/** 左栏折叠后的图标条宽度 */
export const COLLAPSED_LEFT = 64
/** 非阅读页里中栏的最小宽度（只有一块内容，门槛低一些） */
const MAIN_MIN = 480

const FALLBACK = { left: 232, list: 400, right: 360 }

function read(): Persisted {
  const fallback: Persisted = {
    leftCollapsed: false,
    rightCollapsed: false,
    leftWidth: FALLBACK.left,
    listWidth: FALLBACK.list,
    rightWidth: FALLBACK.right,
  }
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as Partial<Persisted>
    return {
      leftCollapsed: Boolean(parsed.leftCollapsed),
      rightCollapsed: Boolean(parsed.rightCollapsed),
      leftWidth: clampWidth(parsed.leftWidth, LEFT_MIN, LEFT_MAX, fallback.leftWidth),
      listWidth: clampWidth(parsed.listWidth, LIST_MIN, LIST_MAX, fallback.listWidth),
      rightWidth: clampWidth(parsed.rightWidth, RIGHT_MIN, RIGHT_MAX, fallback.rightWidth),
    }
  } catch {
    return fallback
  }
}

function clampWidth(value: unknown, min: number, max: number, fallback: number): number {
  if (typeof value !== 'number' || Number.isNaN(value)) return fallback
  return Math.min(max, Math.max(min, Math.round(value)))
}

export const useUiStore = defineStore('ui', () => {
  const initial = read()

  const leftCollapsed = ref(initial.leftCollapsed)
  /**
   * 用户主动收起右栏的意愿。
   *
   * 和「窄屏自动收起」分开存：窄屏下右栏一定不显示，但那是窗口的锅，
   * 不该被记成用户的选择——否则窗口缩一次再放大，右栏就永远回不来了。
   */
  const rightPreference = ref(initial.rightCollapsed)

  /** 用户在拖拽里定下的目标宽度，原样持久化 */
  const wantLeft = ref(initial.leftWidth)
  const wantList = ref(initial.listWidth)
  const wantRight = ref(initial.rightWidth)

  /** 当前是否正在拖拽调整列宽（用于全局禁用 CSS transition，消除拖拽迟滞） */
  const isDragging = ref(false)

  /**
   * 拖拽过程中的瞬时宽度。
   *
   * 拖拽时每秒会来几十次 pointermove。若每次都改 want*，下面的 watch 就会
   * 同步序列化并写几十次 localStorage——这是主线程上的同步 IO，低端机上
   * 拖起来会一顿一顿的。所以拖拽期间只更新这份瞬态值，松手时由
   * commitWidths() 一次性落盘。预算夹取仍然只在 layout 里做一次。
   */
  const resizing = ref<{ side: 'left' | 'list' | 'right'; width: number } | null>(null)

  /** 正在拖的那一栏用瞬态值，其余用持久化的意愿值 */
  function desired(side: 'left' | 'list' | 'right', want: number): number {
    const active = resizing.value
    return active && active.side === side ? active.width : want
  }

  /** 抽屉只在窄屏生效；宽屏下左栏是常驻栏 */
  const drawerOpen = ref(false)
  /** 手机上助手降级为右侧滑入全屏页 */
  const assistantOpen = ref(false)

  const viewportWidth = ref(typeof window === 'undefined' ? 1440 : window.innerWidth)
  /** 手机上列表与正文是两层页面，靠这个标志切换 */
  const mobileReading = ref(false)
  /** 阅读页是否正把列表列和正文列并排摆放（决定三栏的宽度预算怎么分） */
  const readerOpen = ref(false)

  const isMobile = computed(() => viewportWidth.value < 1024)
  const isNarrow = computed(() => viewportWidth.value < 1280)
  /** 窄屏一定收起右栏；宽屏才看用户的选择 */
  const rightCollapsed = computed(() => isNarrow.value || rightPreference.value)

  /**
   * 当前窗口下三栏的实际宽度。
   *
   * 从左到右依次分配，每一栏都拿「窗口剩余宽度减去后面各栏的下限」当自己的上限。
   * 按这个顺序是因为阅读时正文最重要：先保证正文和列表，再给两侧导航让位。
   * 这里是纯函数式的一次计算，不做互相引用的递归。
   */
  const layout = computed(() => {
    const vw = viewportWidth.value
    // 阅读页里中栏被劈成列表 + 正文，两栏各有下限，门槛高得多
    const midFloor = readerOpen.value ? LIST_MIN + READER_MIN : MAIN_MIN

    const rightCeil = Math.max(RIGHT_MIN, Math.min(RIGHT_MAX, vw - LEFT_MIN - midFloor))
    const right = rightCollapsed.value
      ? 0
      : clampWidth(desired('right', wantRight.value), RIGHT_MIN, rightCeil, FALLBACK.right)

    const leftCeil = Math.max(LEFT_MIN, Math.min(LEFT_MAX, vw - right - midFloor))
    const left = leftCollapsed.value
      ? COLLAPSED_LEFT
      : clampWidth(desired('left', wantLeft.value), LEFT_MIN, leftCeil, FALLBACK.left)

    const listCeil = Math.max(
      LIST_MIN,
      Math.min(LIST_MAX, vw - left - right - (readerOpen.value ? READER_MIN : 0)),
    )
    const list = clampWidth(desired('list', wantList.value), LIST_MIN, listCeil, FALLBACK.list)

    return { left, right, list }
  })

  const leftWidth = computed(() => layout.value.left)
  const listWidth = computed(() => layout.value.list)
  const rightWidth = computed(() => layout.value.right)

  function resize(width: number): void {
    viewportWidth.value = width
    if (!isMobile.value) {
      drawerOpen.value = false
      assistantOpen.value = false
      mobileReading.value = false
    }
  }

  function toggleLeft(): void {
    if (isMobile.value) {
      drawerOpen.value = !drawerOpen.value
      return
    }
    leftCollapsed.value = !leftCollapsed.value
  }

  function toggleRight(): void {
    // 手机上助手是独立全屏页，不能靠收起右栏来开关
    if (isMobile.value) {
      assistantOpen.value = !assistantOpen.value
      return
    }
    rightPreference.value = !rightPreference.value
  }

  function openAssistant(): void {
    if (isMobile.value) {
      assistantOpen.value = true
      return
    }
    rightPreference.value = false
  }

  function setLeftWidth(width: number): void {
    wantLeft.value = clampWidth(width, LEFT_MIN, LEFT_MAX, FALLBACK.left)
  }

  function setListWidth(width: number): void {
    wantList.value = clampWidth(width, LIST_MIN, LIST_MAX, FALLBACK.list)
  }

  function setRightWidth(width: number): void {
    wantRight.value = clampWidth(width, RIGHT_MIN, RIGHT_MAX, FALLBACK.right)
  }

  const RANGES: Record<'left' | 'list' | 'right', [number, number, number]> = {
    left: [LEFT_MIN, LEFT_MAX, FALLBACK.left],
    list: [LIST_MIN, LIST_MAX, FALLBACK.list],
    right: [RIGHT_MIN, RIGHT_MAX, FALLBACK.right],
  }

  /** 按下手柄：把当前宽度当起点，进入拖拽（此时还不写盘） */
  function beginResize(side: 'left' | 'list' | 'right', width: number): void {
    const [min, max, fallback] = RANGES[side]
    isDragging.value = true
    resizing.value = { side, width: clampWidth(width, min, max, fallback) }
  }

  /** 拖拽中：只更新瞬态宽度，让 layout 立刻反映出来 */
  function updateResize(side: 'left' | 'list' | 'right', width: number): void {
    const active = resizing.value
    if (!active || active.side !== side) return
    const [min, max, fallback] = RANGES[side]
    active.width = clampWidth(width, min, max, fallback)
  }

  /**
   * 松手：把瞬态宽度落成持久化的意愿值。
   *
   * 必须先赋 want* 再清 resizing——反过来的话 layout 会先回落到旧值，
   * 视觉上闪一下再跳到新宽度。
   */
  function endResize(): void {
    const active = resizing.value
    if (!active) return
    if (active.side === 'left') wantLeft.value = active.width
    else if (active.side === 'list') wantList.value = active.width
    else wantRight.value = active.width
    resizing.value = null
    isDragging.value = false
  }

  /** 阅读页开合正文时中栏的宽度预算会变 */
  function setReaderOpen(open: boolean): void {
    readerOpen.value = open
  }

  function resetWidth(side: 'left' | 'list' | 'right'): void {
    if (side === 'left') wantLeft.value = FALLBACK.left
    else if (side === 'list') wantList.value = FALLBACK.list
    else if (side === 'right') wantRight.value = FALLBACK.right
  }

  watch(
    [leftCollapsed, rightPreference, wantLeft, wantList, wantRight],
    () => {
      const payload: Persisted = {
        leftCollapsed: leftCollapsed.value,
        rightCollapsed: rightPreference.value,
        leftWidth: wantLeft.value,
        listWidth: wantList.value,
        rightWidth: wantRight.value,
      }
      try {
        localStorage.setItem(KEY, JSON.stringify(payload))
      } catch {
        // 隐私模式下 localStorage 会抛，布局退化到默认值即可
      }
    },
    { deep: false },
  )

  return {
    leftCollapsed,
    rightCollapsed,
    leftWidth,
    listWidth,
    rightWidth,
    isDragging,
    drawerOpen,
    assistantOpen,
    viewportWidth,
    mobileReading,
    readerOpen,
    isMobile,
    isNarrow,
    resize,
    toggleLeft,
    toggleRight,
    openAssistant,
    setLeftWidth,
    setListWidth,
    setRightWidth,
    beginResize,
    updateResize,
    endResize,
    setReaderOpen,
    resetWidth,
  }
})
