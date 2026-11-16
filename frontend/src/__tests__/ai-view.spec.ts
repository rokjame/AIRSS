import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AiView from '../views/AiView.vue'

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/ai', name: 'ai', component: AiView },
      { path: '/settings', name: 'settings', component: { template: '<div />' } },
    ],
  })
}

describe('AiView 组件与表单规范验证', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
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
        if (url.includes('/api/search/events')) {
          return new Response(JSON.stringify({ groups: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )
  })

  it('批量处理使用 Ant Design a-select 现代下拉组件而非原生 select', async () => {
    const router = makeRouter()
    await router.push('/ai')
    await router.isReady()

    const wrapper = mount(AiView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    // 确保不再包含任何原生 HTML <select>
    expect(wrapper.findAll('select')).toHaveLength(0)

    // 存在定制的 batch-filter 与 batch-limit a-select
    const filterSelect = wrapper.find('[data-testid="batch-filter"]')
    const limitSelect = wrapper.find('[data-testid="batch-limit"]')
    expect(filterSelect.exists()).toBe(true)
    expect(limitSelect.exists()).toBe(true)
    expect(filterSelect.classes()).toContain('ant-select')
    expect(limitSelect.classes()).toContain('ant-select')
  })

  it('知识库检索输入框与按钮采用统一 rounded-2xl 圆角与焦点环规范', async () => {
    const router = makeRouter()
    await router.push('/ai')
    await router.isReady()

    const wrapper = mount(AiView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    // 切换到知识库 TAB
    const kbTabBtn = wrapper.findAll('button').find((b) => b.text().includes('知识库'))
    expect(kbTabBtn).toBeDefined()
    await kbTabBtn!.trigger('click')
    await flushPromises()

    const queryInput = wrapper.get('[data-testid="kb-query"]')
    expect(queryInput.classes()).toContain('rounded-2xl')
    expect(queryInput.classes()).toContain('focus:ring-2')
    expect(queryInput.classes()).toContain('h-10')

    const searchBtn = wrapper.get('[data-testid="kb-search-btn"]')
    expect(searchBtn.classes()).toContain('rounded-2xl')
    expect(searchBtn.classes()).toContain('h-10')
  })

  it('所有卡片均未配置 hover:-translate-y-* 动效，避免鼠标悬停边缘时高频抖动', async () => {
    const router = makeRouter()
    await router.push('/ai')
    await router.isReady()

    const wrapper = mount(AiView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    const cards = wrapper.findAll('.glass-card')
    expect(cards.length).toBeGreaterThan(0)
    for (const card of cards) {
      expect(card.classes()).not.toContain('hover:-translate-y-0.5')
      expect(card.classes()).not.toContain('hover:-translate-y-1')
    }
  })
})
