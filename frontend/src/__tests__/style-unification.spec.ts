import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

import SubscriptionsView from '@/views/SubscriptionsView.vue'
import AiView from '@/views/AiView.vue'
import SettingsView from '@/views/SettingsView.vue'
import LoginView from '@/views/LoginView.vue'
import ProfileView from '@/views/ProfileView.vue'
import { useFeedStore } from '@/stores/feed'

function makeTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/subscriptions', component: SubscriptionsView },
      { path: '/ai', component: AiView },
      { path: '/settings', component: SettingsView },
      { path: '/login', component: LoginView },
      { path: '/profile', component: ProfileView },
    ],
  })
}

describe('全站排版布局与设计系统规范统一验证', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const feedStore = useFeedStore()
    feedStore.subscriptions = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
        if (url.includes('/api/subscriptions')) {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ unread: 0, total: 0 }), { status: 200 })
        }
        if (url.includes('/api/ai/status')) {
          return new Response(
            JSON.stringify({ enabled: true, supports_embeddings: true, target_language: 'zh-CN' }),
            { status: 200 },
          )
        }
        if (url.includes('/api/kb/documents')) {
          return new Response(
            JSON.stringify({ total: 0, capacity: 50, chunks: 0, documents: [] }),
            { status: 200 },
          )
        }
        if (url.includes('/api/auth/status')) {
          return new Response(
            JSON.stringify({ authenticated: true, user: { id: 1, email: 'admin@airss.com', role: 'admin' }, needs_setup: false, registration_open: true }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )
  })

  it('SubscriptionsView 切换器与全站统一采用 bg-surface-sunken 胶囊数据栏标准规范', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const feedStore = useFeedStore()
    feedStore.subscriptions = []

    const router = makeTestRouter()
    await router.push('/subscriptions')
    await router.isReady()

    const wrapper = mount(SubscriptionsView, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    // 顶栏切换器容器必须是 bg-[var(--bg-surface-sunken)]
    const switcher = wrapper.find('.bg-\\[var\\(--bg-surface-sunken\\)\\]')
    expect(switcher.exists()).toBe(true)

    // 活跃项必须呈现为 raised card 质感与 primary-color，而非硬编码大色块
    const mineBtn = wrapper.findAll('button').find((b) => b.text().includes('我的订阅'))
    expect(mineBtn).toBeDefined()
    expect(mineBtn!.classes()).toContain('bg-[var(--bg-surface-raised)]')
    expect(mineBtn!.classes()).toContain('text-[var(--primary-color)]')
  })

  it('AiView 顶栏分段控制器采用相同标准规范，且主面板采用 max-w-4xl 规范容器', async () => {
    const router = makeTestRouter()
    await router.push('/ai')
    await router.isReady()

    const wrapper = mount(AiView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const batchTabBtn = wrapper.get('[data-testid="ai-tab-batch"]')
    expect(batchTabBtn.classes()).toContain('bg-[var(--bg-surface-raised)]')
    expect(batchTabBtn.classes()).toContain('text-[var(--primary-color)]')

    // 主容器对齐 SettingsView 的 max-w-4xl 黄金排版规格
    const container = wrapper.find('.max-w-4xl')
    expect(container.exists()).toBe(true)
  })

  it('全站次级主工作台（设置、订阅、AI智库）统一采用左右双栏全高结构与同构侧边栏规格', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = makeTestRouter()

    // 1. 测试 SettingsView
    await router.push('/settings')
    await router.isReady()
    const settingsWrapper = mount(SettingsView, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const settingsAside = settingsWrapper.find('aside')
    expect(settingsAside.exists()).toBe(true)
    expect(settingsAside.classes()).toContain('md:w-64')
    expect(settingsAside.classes()).toContain('lg:w-72')
    expect(settingsWrapper.find('aside .h-12').exists()).toBe(true)
    expect(settingsWrapper.find('main .max-w-4xl').exists()).toBe(true)

    // 2. 测试 SubscriptionsView
    await router.push('/subscriptions')
    await router.isReady()
    const subWrapper = mount(SubscriptionsView, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const subAside = subWrapper.find('aside')
    expect(subAside.exists()).toBe(true)
    expect(subAside.classes()).toContain('md:w-64')
    expect(subAside.classes()).toContain('lg:w-72')
    expect(subWrapper.find('aside .h-12').exists()).toBe(true)
    expect(subWrapper.find('main .max-w-4xl').exists()).toBe(true)

    // 3. 测试 AiView
    await router.push('/ai')
    await router.isReady()
    const aiWrapper = mount(AiView, { global: { plugins: [pinia, router] } })
    await flushPromises()
    const aiAside = aiWrapper.find('aside')
    expect(aiAside.exists()).toBe(true)
    expect(aiAside.classes()).toContain('md:w-64')
    expect(aiAside.classes()).toContain('lg:w-72')
    expect(aiWrapper.find('aside .h-12').exists()).toBe(true)
    expect(aiWrapper.find('main .max-w-4xl').exists()).toBe(true)
  })

  it('LoginView 登录/注册表单控件彻底清除写死的硬编码 indigo/purple 颜色', async () => {
    const router = makeTestRouter()
    await router.push('/login')
    await router.isReady()

    const wrapper = mount(LoginView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const html = wrapper.html()
    expect(html).not.toContain('from-indigo-600')
    expect(html).not.toContain('to-violet-600')
    expect(html).not.toContain('ring-indigo-500')
  })

  it('ProfileView 彻底清除写死的硬编码 indigo/emerald 样式', async () => {
    const router = makeTestRouter()
    await router.push('/profile')
    await router.isReady()

    const wrapper = mount(ProfileView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const html = wrapper.html()
    expect(html).not.toContain('from-indigo-600')
    expect(html).not.toContain('bg-indigo-500/10')
    expect(html).not.toContain('bg-emerald-500')
  })
})
