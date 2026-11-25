import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SettingsView from '@/views/SettingsView.vue'
import { useSessionStore } from '@/stores/session'

const CONFIG = {
  provider: 'openai_compatible',
  base_url: 'http://127.0.0.1:1234/v1',
  api_key: 'sk-****abcd',
  api_key_set: true,
  models: {
    default: 'gpt-4o-mini',
    summary: '',
    translate: '',
    chat: '',
    embedding: '',
  },
  auto_translate_titles: false,
  target_language: '简体中文',
  monthly_budget_micros: 10_000_000,
  tagging_enabled: false,
  tagging_interval_minutes: 60,
  tagging_max_per_run: 20,
  tagging_daily_limit: 0,
  tagging_pending: 1234,
  configured: true,
  supports_embeddings: false,
}

interface Calls {
  models: number
  tests: number
  saves: number
  bodies: unknown[]
  testBodies: unknown[]
}

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/settings', name: 'settings', component: SettingsView }],
  })
}

/**
 * 后台桩。models 响应由 `modelsResult` 控制，用例可以换成失败形态。
 * 单独的 saves 计数用来断言「保存密钥」真的发了一次 PUT。
 *
 * 其余接口也要给合法的空值形状：页面挂载时会同时拉用户、清理、媒体、
 * 高级设置，返回 `{}` 会让 a-table 收到 undefined 而炸掉。
 */
function stubBackend(modelsResult: unknown): Calls {
  const calls: Calls = { models: 0, tests: 0, saves: 0, bodies: [], testBodies: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/api/admin/ai/test')) {
        calls.tests += 1
        calls.testBodies.push(init?.body ? JSON.parse(String(init.body)) : null)
        return new Response(
          JSON.stringify({ ok: true, model: 'draft-model', message: '连接正常' }),
          { status: 200 },
        )
      }
      if (url.includes('/api/admin/ai/models')) {
        calls.models += 1
        calls.bodies.push(init?.body ? JSON.parse(String(init.body)) : null)
        return new Response(JSON.stringify(modelsResult), { status: 200 })
      }
      if (url.includes('/api/admin/ai/config')) {
        if (init?.method === 'PUT') {
          calls.saves += 1
          calls.bodies.push(init.body ? JSON.parse(String(init.body)) : null)
          return new Response(JSON.stringify(CONFIG), { status: 200 })
        }
        return new Response(JSON.stringify(CONFIG), { status: 200 })
      }
      if (url.includes('/api/admin/users')) {
        return new Response(JSON.stringify([]), { status: 200 })
      }
      if (url.includes('/api/admin/settings')) {
        return new Response(JSON.stringify({ registration_open: false }), { status: 200 })
      }
      if (url.includes('/api/storage/cleanup')) {
        return new Response(
          JSON.stringify({
            enabled: false,
            keep_days: 30,
            keep_starred: true,
            cleanable_contents: 0,
            protected_articles: 0,
            config: { enabled: false, keep_days: 30, keep_starred: true },
          }),
          { status: 200 },
        )
      }
      if (url.includes('/api/media/stats')) {
        return new Response(
          JSON.stringify({
            enabled: true,
            max_size_mb: 512,
            max_age_days: 30,
            files: 0,
            bytes: 0,
          }),
          { status: 200 },
        )
      }
      if (url.includes('/api/settings')) {
        return new Response(JSON.stringify({ settings: [] }), { status: 200 })
      }
      if (url.includes('/api/auth/status')) {
        return new Response(
          JSON.stringify({ user: { id: 1, email: 'a@b.com', role: 'admin' } }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({}), { status: 200 })
    }),
  )
  return calls
}

async function mountSettings() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const session = useSessionStore()
  session.status = { user: { id: 1, email: 'a@b.com', role: 'admin' } } as never

  const router = makeRouter()
  await router.push('/settings?tab=ai-config')
  await router.isReady()

  const wrapper = mount(SettingsView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return wrapper
}

describe('设置页 AI 面板：密钥保存与模型下拉', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.unstubAllGlobals()
    // ant-design-vue 的响应式断点订阅要 matchMedia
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
  })

  it('密钥输入框旁边有独立的保存按钮，不必滚到页面底部', async () => {
    stubBackend({ ok: true, models: [], message: '' })
    const wrapper = await mountSettings()

    const saveButtons = wrapper
      .findAll('button')
      .filter((b) => b.text().trim() === '保存密钥')
    expect(saveButtons).toHaveLength(1)

    // 它必须和密钥输入框在同一个容器里，而不是底部那个总保存按钮
    const keyInput = wrapper.find('input[type="password"]')
    expect(keyInput.exists()).toBe(true)
    expect(keyInput.element.parentElement?.parentElement?.textContent).toContain('保存密钥')
  })

  it('点保存密钥会提交一次配置', async () => {
    const calls = stubBackend({ ok: true, models: [], message: '' })
    const wrapper = await mountSettings()

    const save = wrapper.findAll('button').find((b) => b.text().trim() === '保存密钥')
    await save!.trigger('click')
    await flushPromises()

    expect(calls.saves).toBe(1)
  })

  it('打开页面就自动拉模型清单，模型输入框能下拉选', async () => {
    const calls = stubBackend({
      ok: true,
      models: ['gpt-4o-mini', 'o3-mini'],
      message: '',
    })
    const wrapper = await mountSettings()
    await flushPromises()

    expect(calls.models).toBe(1)
    // 模型字段用 a-auto-complete（渲染成 combobox），不是纯文本框
    const combos = wrapper.findAll('input[role="combobox"]')
    expect(combos.length).toBeGreaterThanOrEqual(4)
    expect(wrapper.text()).toContain('已从服务商读取 2 个模型')
  })

  it('手动点「获取模型列表」会把未保存的表单值一起发过去', async () => {
    const calls = stubBackend({ ok: true, models: ['m1'], message: '' })
    const wrapper = await mountSettings()
    await flushPromises()

    await wrapper.find('input[placeholder*="api.deepseek.com"]').setValue('http://127.0.0.1:9999/v1')
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('获取模型列表'))
    await fetchBtn!.trigger('click')
    await flushPromises()

    expect(calls.models).toBe(2)
    const last = calls.bodies.at(-1) as { base_url?: string }
    expect(last.base_url).toBe('http://127.0.0.1:9999/v1')
  })

  it('上游拿不到清单时保留手填能力，不算错误', async () => {
    stubBackend({ ok: false, models: [], message: '该服务地址没有提供模型清单接口' })
    const wrapper = await mountSettings()
    await flushPromises()

    expect(wrapper.text()).toContain('点右侧按钮从服务商读取模型清单')
    // 输入框仍然可用
    expect(wrapper.findAll('input[role="combobox"]').length).toBeGreaterThanOrEqual(4)
  })

  it('点击「测试 API 连通性」会把未保存的地址、密钥与默认模型一并提交', async () => {
    const calls = stubBackend({ ok: true, models: ['gpt-4o-mini'], message: '' })
    const wrapper = await mountSettings()
    await flushPromises()

    await wrapper.find('input[placeholder*="api.deepseek.com"]').setValue('http://127.0.0.1:8787/v1')
    await wrapper.find('input[type="password"]').setValue('sk-draft-123')
    await wrapper.findAll('.model-picker input[role="combobox"]')[0]!.setValue('deepseek-v4.1-flash-free')

    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('测试 API 连通性'))
    await testBtn!.trigger('click')
    await flushPromises()

    expect(calls.tests).toBe(1)
    expect(calls.testBodies[0]).toEqual({
      provider: 'openai_compatible',
      base_url: 'http://127.0.0.1:8787/v1',
      api_key: 'sk-draft-123',
      model: 'deepseek-v4.1-flash-free',
    })
  })
})

describe('设置页 AI 面板：标签抽取的开关与限量', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.unstubAllGlobals()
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
  })

  /** 三个限速数字框：间隔 / 每轮篇数 / 每日上限。 */
  function limitInputs(wrapper: Awaited<ReturnType<typeof mountSettings>>) {
    return wrapper.findAll('.ant-input-number input')
  }

  /**
   * 标签开关。不能用「页面上最后一个 switch」——其余标签页是 v-show，
   * 那些开关仍在 DOM 里，顺序会随模板调整而变。
   */
  function taggingSwitch(wrapper: Awaited<ReturnType<typeof mountSettings>>) {
    return wrapper.find('[data-testid="switch-tagging"]')
  }

  it('关闭标签时三个限量输入框是禁用的，并显示积压篇数', async () => {
    stubBackend({ ok: true, models: [], message: '' })
    const wrapper = await mountSettings()

    expect(limitInputs(wrapper)).toHaveLength(3)
    for (const input of limitInputs(wrapper)) {
      expect((input.element as HTMLInputElement).disabled).toBe(true)
    }
    expect(wrapper.text()).toContain('1234')
    expect(wrapper.text()).toContain('篇待抽取')
  })

  it('打开开关后输入框可用，并按间隔与每轮篇数算出每日估算', async () => {
    stubBackend({ ok: true, models: [], message: '' })
    const wrapper = await mountSettings()

    await taggingSwitch(wrapper).trigger('click')
    await flushPromises()

    for (const input of limitInputs(wrapper)) {
      expect((input.element as HTMLInputElement).disabled).toBe(false)
    }
    // 60 分钟一轮、每轮 20 篇 → 一天 24 轮 480 篇
    expect(wrapper.text()).toContain('480')
  })

  it('保存时把三项限量一起提交，后端才不会退回默认值', async () => {
    const calls = stubBackend({ ok: true, models: [], message: '' })
    const wrapper = await mountSettings()

    await taggingSwitch(wrapper).trigger('click')
    const inputs = limitInputs(wrapper)
    await inputs[0]!.setValue('15')
    await inputs[1]!.setValue('5')
    await inputs[2]!.setValue('120')

    const save = wrapper.findAll('button').find((b) => b.text().includes('保存 AI 配置与调度策略'))
    await save!.trigger('click')
    await flushPromises()

    expect(calls.saves).toBe(1)
    const body = calls.bodies.at(-1) as Record<string, number | boolean>
    expect(body.tagging_enabled).toBe(true)
    expect(body.tagging_interval_minutes).toBe(15)
    expect(body.tagging_max_per_run).toBe(5)
    expect(body.tagging_daily_limit).toBe(120)
  })
})
