/**
 * 分栏宽度拖拽的持久化时机。
 *
 * 拖拽时每秒几十次 pointermove，如果每次都写 localStorage，就在主线程上做
 * 了几十次同步 IO。这里钉住：拖拽期间只改瞬态值，松手才落盘。
 */

import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'

import PaneSplitter from '../components/PaneSplitter.vue'
import { LIST_MAX, LIST_MIN, useUiStore } from '../stores/ui'

const KEY = 'airss.layout.v1'

function readPersisted(): { listWidth: number } | null {
  const raw = localStorage.getItem(KEY)
  return raw ? (JSON.parse(raw) as { listWidth: number }) : null
}

/**
 * jsdom 没有 PointerEvent，而 trigger() 内部的赋值会撞上 MouseEvent 上
 * clientX 的只读 getter（抛 "Cannot set property clientX"）。直接用同名
 * MouseEvent 派发，处理函数读到的 clientX 是一样的。
 */
function pointer(el: Element, type: string, init: MouseEventInit = {}): void {
  el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, ...init }))
}

describe('分栏拖拽宽度持久化', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    window.innerWidth = 1600
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('拖拽过程中不写 localStorage，松手才写入最终宽度', async () => {
    const ui = useUiStore()
    ui.resize(1600)
    await nextTick()
    const before = ui.listWidth

    const wrapper = mount(PaneSplitter, { props: { side: 'list' } })
    const handle = wrapper.find('[role="separator"]').element

    pointer(handle, 'pointerdown', { clientX: 0, button: 0 })
    const setItem = vi.spyOn(Storage.prototype, 'setItem')

    pointer(handle, 'pointermove', { clientX: 20 })
    pointer(handle, 'pointermove', { clientX: 40 })
    pointer(handle, 'pointermove', { clientX: 60 })
    await nextTick()

    expect(ui.listWidth).toBe(before + 60)
    // 拖拽期间一次都不该写盘
    expect(setItem).not.toHaveBeenCalled()

    pointer(handle, 'pointerup', { clientX: 60 })
    await nextTick()

    expect(ui.listWidth).toBe(before + 60)
    expect(readPersisted()?.listWidth).toBe(before + 60)
  })

  it('拖拽中的宽度仍受单栏上下限约束', async () => {
    const ui = useUiStore()
    ui.resize(1600)
    await nextTick()

    const wrapper = mount(PaneSplitter, { props: { side: 'list' } })
    const handle = wrapper.find('[role="separator"]').element

    pointer(handle, 'pointerdown', { clientX: 0, button: 0 })
    pointer(handle, 'pointermove', { clientX: 5000 })
    await nextTick()
    expect(ui.listWidth).toBe(LIST_MAX)

    pointer(handle, 'pointermove', { clientX: -5000 })
    await nextTick()
    expect(ui.listWidth).toBe(LIST_MIN)

    pointer(handle, 'pointerup', { clientX: -5000 })
    await nextTick()
    expect(readPersisted()?.listWidth).toBe(LIST_MIN)
  })

  it('右栏向左拖动变宽', async () => {
    const ui = useUiStore()
    ui.resize(1600)
    await nextTick()
    const before = ui.rightWidth

    const wrapper = mount(PaneSplitter, { props: { side: 'right' } })
    const handle = wrapper.find('[role="separator"]').element

    pointer(handle, 'pointerdown', { clientX: 500, button: 0 })
    pointer(handle, 'pointermove', { clientX: 440 })
    await nextTick()
    pointer(handle, 'pointerup', { clientX: 440 })
    await nextTick()

    expect(ui.rightWidth).toBe(before + 60)
  })

  it('双击手柄复位到默认宽度并落盘', async () => {
    const ui = useUiStore()
    ui.resize(1600)
    ui.setListWidth(600)
    await nextTick()
    expect(ui.listWidth).toBe(600)

    const wrapper = mount(PaneSplitter, { props: { side: 'list' } })
    const handle = wrapper.find('[role="separator"]').element
    handle.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
    await nextTick()

    expect(ui.listWidth).toBe(400)
    expect(readPersisted()?.listWidth).toBe(400)
  })
})
