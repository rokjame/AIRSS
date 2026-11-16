import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createRouter, createWebHashHistory } from 'vue-router'

import NotificationCenter from '../components/NotificationCenter.vue'
import type { NotificationItem } from '../api'

function entry(overrides: Partial<NotificationItem> = {}): NotificationItem {
  return {
    id: 1,
    kind: 'feed_failure',
    level: 'warning',
    title: '「少数派」连续抓取失败',
    detail: '已连续 3 次失败，最后一次错误：连接超时',
    link: '/subscriptions',
    created_at: new Date().toISOString(),
    read: false,
    ...overrides,
  }
}

interface StubOptions {
  items?: NotificationItem[]
  unread?: number
  nextCursor?: number | null
  onCall?: (url: string, init?: RequestInit) => void
}

function stub(options: StubOptions = {}) {
  const items = options.items ?? []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = String(input)
      options.onCall?.(url, init)
      if (url.includes('/api/notifications/unread')) {
        return new Response(JSON.stringify({ unread: options.unread ?? 0 }), { status: 200 })
      }
      if (url.includes('/api/notifications/read')) {
        return new Response(JSON.stringify({ updated: 1, unread: 0 }), { status: 200 })
      }
      if (url.includes('/api/notifications')) {
        return new Response(
          JSON.stringify({
            items,
            next_cursor: options.nextCursor ?? null,
            unread: options.unread ?? items.filter((item) => !item.read).length,
          }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
}

function makeRouter() {
  return createRouter({
    history: createWebHashHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div />' } },
      { path: '/subscriptions', name: 'subscriptions', component: { template: '<div />' } },
    ],
  })
}

async function mountCenter() {
  const router = makeRouter()
  await router.push('/')
  const wrapper = mount(NotificationCenter, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

async function openPanel(wrapper: Awaited<ReturnType<typeof mountCenter>>['wrapper']) {
  await wrapper.find('[data-testid="notification-trigger"]').trigger('click')
  await flushPromises()
}

describe('NotificationCenter 通知中心', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('挂载即查未读数，有未读时显示徽标', async () => {
    const urls: string[] = []
    stub({ unread: 3, onCall: (url) => urls.push(url) })

    const { wrapper } = await mountCenter()

    expect(urls.some((url) => url.includes('/api/notifications/unread'))).toBe(true)
    expect(wrapper.find('[data-testid="notification-badge"]').text()).toBe('3')
  })

  it('没有未读时不显示徽标', async () => {
    stub({ unread: 0 })
    const { wrapper } = await mountCenter()
    expect(wrapper.find('[data-testid="notification-badge"]').exists()).toBe(false)
  })

  it('未读上百时徽标封顶 99+', async () => {
    stub({ unread: 128 })
    const { wrapper } = await mountCenter()
    expect(wrapper.find('[data-testid="notification-badge"]').text()).toBe('99+')
  })

  it('打开面板后拉列表并渲染标题与正文', async () => {
    stub({
      unread: 1,
      items: [entry({ id: 7, title: '「阮一峰」恢复抓取', detail: '已恢复' })],
    })
    const { wrapper } = await mountCenter()
    await openPanel(wrapper)

    const panel = wrapper.find('[data-testid="notification-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('「阮一峰」恢复抓取')
    expect(panel.text()).toContain('已恢复')
  })

  it('空收件箱给出说明文案', async () => {
    stub({ unread: 0, items: [] })
    const { wrapper } = await mountCenter()
    await openPanel(wrapper)

    expect(wrapper.find('[data-testid="notification-empty"]').exists()).toBe(true)
  })

  it('全部已读按钮调用接口并清掉徽标', async () => {
    const calls: string[] = []
    stub({
      unread: 2,
      items: [entry({ id: 1 }), entry({ id: 2 })],
      onCall: (url, init) => {
        if (init?.method === 'POST') calls.push(url)
      },
    })
    const { wrapper } = await mountCenter()
    await openPanel(wrapper)

    await wrapper.find('[data-testid="notification-mark-read"]').trigger('click')
    await flushPromises()

    expect(calls.some((url) => url.includes('/api/notifications/read'))).toBe(true)
    expect(wrapper.find('[data-testid="notification-badge"]').exists()).toBe(false)
  })

  it('点击条目标记已读并跳到 link', async () => {
    const calls: { url: string; method: string | undefined }[] = []
    stub({
      unread: 1,
      items: [entry({ id: 9, link: '/subscriptions' })],
      onCall: (url, init) => calls.push({ url, method: init?.method }),
    })
    const { wrapper, router } = await mountCenter()
    await openPanel(wrapper)

    await wrapper.find('[data-testid="notification-9"]').trigger('click')
    await flushPromises()

    expect(calls.some((call) => call.url.includes('/api/notifications/read'))).toBe(true)
    expect(router.currentRoute.value.path).toBe('/subscriptions')
  })

  it('还有更早的通知时展示加载更多', async () => {
    stub({ unread: 1, items: [entry({ id: 3 })], nextCursor: 3 })
    const { wrapper } = await mountCenter()
    await openPanel(wrapper)

    expect(wrapper.find('[data-testid="notification-more"]').exists()).toBe(true)
  })

  it('点击面板外部会收起', async () => {
    stub({ unread: 1, items: [entry({ id: 4 })] })
    const { wrapper } = await mountCenter()
    await openPanel(wrapper)
    expect(wrapper.find('[data-testid="notification-panel"]').exists()).toBe(true)

    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()

    expect(wrapper.find('[data-testid="notification-panel"]').exists()).toBe(false)
  })

  it('未读数请求失败时不打扰用户，也不显示徽标', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('network down')
      }),
    )
    const { wrapper } = await mountCenter()

    expect(wrapper.find('[data-testid="notification-badge"]').exists()).toBe(false)
  })
})
