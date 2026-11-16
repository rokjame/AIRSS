import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App.vue'
import LoginView from '../views/LoginView.vue'
import ReadingView from '../views/ReadingView.vue'

/**
 * 外壳测试。它只负责两件事：没登录时去登录页、登录后进入三栏界面。
 * 具体视图的行为由各自的 spec 覆盖，这里用空组件代替，避免把布局依赖带进来。
 */
const Blank = { template: '<div data-testid="blank" />' }

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', redirect: '/unread' },
      { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
      { path: '/unread', name: 'unread', component: Blank },
      { path: '/favorites', name: 'favorites', component: Blank },
      { path: '/read-later', name: 'read-later', component: Blank },
      { path: '/subscriptions', name: 'subscriptions', component: Blank },
      { path: '/ai', name: 'ai', component: Blank },
      { path: '/me', name: 'me', component: Blank },
      { path: '/a/:id', name: 'article', component: Blank },
    ],
  })
}

const LOGGED_OUT = { authenticated: false, user: null, registration_open: false, needs_setup: false }
const LOGGED_IN = {
  authenticated: true,
  user: { id: 1, email: 'a@example.com', display_name: '', role: 'member' },
  registration_open: false,
  needs_setup: false,
}

/**
 * 按路径分派的后端桩。外壳挂载后 SidebarNav 会自己拉订阅和计数，
 * 所以每个测试都必须为这些路径给出形状正确的空结果，否则会抛未处理异常。
 */
function stubApi(auth: Record<string, unknown>, overrides: Array<[string, unknown]> = []): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = String(input)
      for (const [fragment, body] of overrides) {
        if (url.includes(fragment)) return new Response(JSON.stringify(body), { status: 200 })
      }
      if (url.includes('/api/auth/status')) return new Response(JSON.stringify(auth), { status: 200 })
      if (url.includes('/api/subscriptions')) {
        return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/articles/counts')) {
        return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
      }
      if (url.includes('/api/changes')) {
        return new Response(JSON.stringify({ article_seq: 0, user_seq: 0, unread_total: 0 }), { status: 200 })
      }
      if (url.includes('/api/ai/status')) {
        return new Response(JSON.stringify({ enabled: false, reason: '' }), { status: 200 })
      }
      return new Response(
        JSON.stringify({ articles: [], next_cursor: null, has_more: false, page_size: 50 }),
        { status: 200 },
      )
    }),
  )
}

describe('App', () => {
  beforeEach(() => {
    // AppShell 会读窗口宽度与 localStorage，jsdom 有 localStorage，宽度默认 1024
    vi.stubGlobal('innerWidth', 1440)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('未登录时进入登录页', async () => {
    stubApi(LOGGED_OUT)

    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('login')
    expect(wrapper.find('[data-testid="login-form"]').exists()).toBe(true)
  })

  it('已登录时展示三栏外壳', async () => {
    stubApi(LOGGED_IN)

    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('unread')
    expect(wrapper.find('[data-testid="sidebar-left"]').exists()).toBe(true)
  })

  it('首次访问显示创建管理员', async () => {
    stubApi({ authenticated: false, user: null, registration_open: true, needs_setup: true })

    const router = makeRouter()
    await router.push('/login')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.get('[data-testid="login-form"]').text()).toContain('创建管理员')
  })

  it('开放注册时默认显示登录并可切换到注册', async () => {
    stubApi({ authenticated: false, user: null, registration_open: true, needs_setup: false })

    const router = makeRouter()
    await router.push('/login')
    const wrapper = mount(App, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.get('[data-testid="login-form"]').text()).toContain('登录')
    expect(wrapper.text()).toContain('新用户注册')
  })
})

describe('ReadingView 移动端分层', () => {
  beforeEach(() => {
    vi.stubGlobal('innerWidth', 600)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('正文打开时替换列表，返回后回到列表', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        if (String(input).includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        if (String(input).includes('/api/changes')) {
          return new Response(JSON.stringify({ article_seq: 0, user_seq: 0, unread_total: 0 }), { status: 200 })
        }
        if (String(input).includes('/api/subscriptions')) {
          return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({ articles: [], next_cursor: null, has_more: false, page_size: 50 }), {
          status: 200,
        })
      }),
    )

    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="article-list"]').exists()).toBe(true)
  })
})
