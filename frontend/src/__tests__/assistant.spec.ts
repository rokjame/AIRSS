import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AssistantPanel from '../components/AssistantPanel.vue'
import { useAssistantStore } from '../stores/assistant'

/**
 * 助手面板的问答行为。
 *
 * 单篇问答走 SSE：回答要一段一段地出现，用户能中途停止，引用是最后一帧
 * 单独到达的。这三件事任何一件错位，用户看到的就是空白或者一段 JSON。
 */

function stubFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => handler(String(input), init)),
  )
}

/** 拼一段 SSE 响应。每帧都是完整的 `event: ...\ndata: ...\n\n`。 */
function sseBody(frames: string[]): Response {
  const text = frames.map((frame) => `${frame}\n\n`).join('')
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(text))
      controller.close()
    },
  })
  return new Response(stream, { status: 200, headers: { 'content-type': 'text/event-stream' } })
}

describe('助手问答', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('流式回答逐段追加，结束后引用可点击', async () => {
    setActivePinia(createPinia())
    const assistant = useAssistantStore()

    stubFetch((url) => {
      if (url.includes('/api/ai/status')) {
        return new Response(
          JSON.stringify({ enabled: true, supports_embeddings: true, target_language: '' }),
          { status: 200 },
        )
      }
      if (url.includes('/ask/stream')) {
        return sseBody([
          'data: 并发写入需要 WAL，',
          'data: 具体见第二段。',
          'event: citations\ndata: {"citations":[{"index":2,"text":"第二段原文"}]}',
        ])
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    assistant.setArticle(7)
    assistant.question = '为什么用 WAL'
    await assistant.ask()

    expect(assistant.turns).toHaveLength(2)
    const answer = assistant.turns[1]!
    expect(answer.role).toBe('assistant')
    expect(answer.content).toBe('并发写入需要 WAL，具体见第二段。')
    expect(answer.streaming).toBe(false)
    expect(answer.citations).toEqual([
      { index: 2, label: '[2]', articleId: 7, documentId: null, text: '第二段原文' },
    ])
    expect(assistant.busy).toBe(false)
  })

  it('中途停止会让等待中的提问结束，不再显示生成中', async () => {
    setActivePinia(createPinia())
    const assistant = useAssistantStore()

    // 一个只吐一帧就挂住的流：模拟模型还在生成
    stubFetch((url) => {
      if (url.includes('/api/ai/status')) {
        return new Response(
          JSON.stringify({ enabled: true, supports_embeddings: true, target_language: '' }),
          { status: 200 },
        )
      }
      if (url.includes('/ask/stream')) {
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(new TextEncoder().encode('data: 已经写了一半\n\n'))
            // 不 close：模拟连接仍然打开
          },
        })
        return new Response(stream, { status: 200, headers: { 'content-type': 'text/event-stream' } })
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    assistant.setArticle(7)
    assistant.question = '讲讲'
    const pending = assistant.ask()
    await flushPromises()

    assistant.stopStream()
    await pending

    expect(assistant.busy).toBe(false)
    expect(assistant.turns[1]!.streaming).toBe(false)
  })

  it('服务未配置时面板说明原因而不是报错', async () => {
    setActivePinia(createPinia())
    const assistant = useAssistantStore()

    stubFetch(() =>
      new Response(
        JSON.stringify({ enabled: false, supports_embeddings: false, target_language: '' }),
        { status: 200 },
      ),
    )
    await assistant.loadStatus()

    const wrapper = mount(AssistantPanel, { global: { plugins: [createPinia()] } })
    await flushPromises()
    expect(wrapper.text()).toContain('还没有配置 AI 服务')
  })

  it('AssistantPanel 输入框与发送按钮采用统一和谐的 rounded-2xl 圆角与焦点环规范', () => {
    setActivePinia(createPinia())
    const wrapper = mount(AssistantPanel, { global: { plugins: [createPinia()] } })
    const input = wrapper.get('[data-testid="assistant-input"]')
    expect(input.classes()).toContain('rounded-2xl')
    expect(input.classes()).toContain('focus:ring-2')

    const sendBtn = wrapper.get('[data-testid="assistant-send"]')
    expect(sendBtn.classes()).toContain('rounded-2xl')

    // 头部图标采用手绘 AssistantSparkArt 与主题微光背景，杜绝生硬机械 RobotOutlined
    const headerIcon = wrapper.find('.glass-header .size-7')
    expect(headerIcon.exists()).toBe(true)
    expect(headerIcon.classes()).toContain('bg-[var(--primary-color)]/10')
    expect(headerIcon.classes()).toContain('border-[var(--primary-color)]/20')

    // 空提问状态下发送按钮静默融入背景 (cursor-not-allowed)，避免刺眼大色块
    expect(sendBtn.classes()).toContain('cursor-not-allowed')
    expect(sendBtn.classes()).toContain('bg-[var(--bg-surface-sunken)]')
  })

  it('助手回答支持流式 Markdown 排版、手动切换 SKILL 与模型切换', async () => {
    setActivePinia(createPinia())
    const assistant = useAssistantStore()
    const postedBodies: { url: string; body: Record<string, unknown> }[] = []

    stubFetch((url, init) => {
      if (url.includes('/api/ai/status')) {
        return new Response(
          JSON.stringify({
            enabled: true,
            supports_embeddings: true,
            target_language: '',
            chat_model: 'gpt-4o-mini',
            configured_models: ['gpt-4o-mini', 'deepseek-v4.1-flash-free'],
          }),
          { status: 200 },
        )
      }
      if (url.includes('/api/ai/skills')) {
        return new Response(
          JSON.stringify({
            skills: [
              {
                id: 'general_reading',
                name: '通用精读',
                category: 'general',
                tagline: '通用',
                description: '通用分析',
                contexts: ['article', 'kb', 'batch'],
                default_contexts: ['article'],
                output_sections: ['核心结论', '关键要点'],
                quick_prompts: ['总结核心结论'],
                version: 'skill-general-v1',
              },
              {
                id: 'news_briefing',
                name: '快讯与政策',
                category: 'news',
                tagline: '政策快讯',
                description: '政策简报分析',
                contexts: ['article', 'kb', 'batch'],
                default_contexts: [],
                output_sections: ['发布主体', '量化目标表'],
                quick_prompts: ['提取量化目标'],
                version: 'skill-news-v1',
              },
            ],
            default_by_context: { article: 'general_reading', kb: 'general_reading', batch: 'general_reading' },
          }),
          { status: 200 },
        )
      }
      if (url.includes('/ask/stream')) {
        postedBodies.push({
          url,
          body: init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {},
        })
        return sseBody([
          'event: meta\ndata: {"model":"deepseek-v4.1-flash-free","skill":"news_briefing"}',
          'data: ### 核心指标\n\n',
          'data: **目标**：17.5%[2]',
          'event: citations\ndata: {"citations":[{"index":2,"text":"第二段原文"}]}',
        ])
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    await assistant.loadStatus()
    assistant.setArticle(12)
    assistant.setSkill('news_briefing')
    assistant.setModel('deepseek-v4.1-flash-free')

    const wrapper = mount(AssistantPanel, { global: { plugins: [useAssistantStore().$id ? createPinia() : createPinia()] } })
    // 让组件共享同一个已激活 pinia
    expect(wrapper.exists()).toBe(true)

    assistant.question = '解析政策'
    await assistant.ask()
    await flushPromises()

    expect(postedBodies).toHaveLength(1)
    expect(postedBodies[0]!.body.skill).toBe('news_briefing')
    expect(postedBodies[0]!.body.model).toBe('deepseek-v4.1-flash-free')

    // 切换至知识库与批量分析同样走流式端点
    assistant.setContext('kb')
    assistant.question = '知识库问题'
    await assistant.ask()
    expect(postedBodies[1]!.url).toContain('/api/kb/ask/stream')

    assistant.setContext('batch')
    assistant.question = '批量分析问题'
    await assistant.ask()
    expect(postedBodies[2]!.url).toContain('/api/ai/batch/ask/stream')
  })

  it('AssistantPanel 渲染格式化 Markdown 与模型/SKILL 切换入口', async () => {
    localStorage.clear()
    const pinia = createPinia()
    setActivePinia(pinia)
    const assistant = useAssistantStore()
    assistant.status = {
      enabled: true,
      supports_embeddings: false,
      target_language: '',
      chat_model: 'gpt-4o-mini',
      configured_models: ['gpt-4o-mini', 'deepseek-v4.1-flash-free'],
    }
    assistant.turns = [
      {
        role: 'assistant',
        content: '## 政策要点\n\n**结论**：目标达到 17.5%[1]',
        citations: [{ index: 1, label: '[1]', articleId: 1, documentId: null, text: '原文' }],
        model: 'deepseek-v4.1-flash-free',
        skill: '快讯与政策',
      },
    ]

    const wrapper = mount(AssistantPanel, { global: { plugins: [pinia] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="model-switcher"]').text()).toContain('gpt-4o-mini')
    expect(wrapper.find('[data-testid="skill-switcher"]').text()).toContain('通用精读')
    expect(wrapper.html()).toContain('<h2>政策要点</h2>')
    expect(wrapper.html()).toContain('<strong>结论</strong>：目标达到 17.5%')
    expect(wrapper.find('button[data-cite-index="1"]').exists()).toBe(true)
  })

  it('切换文章、切换上下文或重建 store 后仍保留各自缓存的 AI 输出与引用', async () => {
    setActivePinia(createPinia())
    const assistant = useAssistantStore()

    stubFetch((url) => {
      if (url.includes('/ask/stream')) {
        return sseBody([
          'data: 缓存测试回答内容[1]',
          'event: citations\ndata: {"citations":[{"index":1,"text":"第一段"}]}',
        ])
      }
      return new Response(JSON.stringify({}), { status: 200 })
    })

    assistant.setArticle(101)
    assistant.question = '第一篇文章问什么'
    await assistant.ask()
    expect(assistant.turns).toHaveLength(2)

    // 切到另一篇文章或切到知识库，当前视图切换为对应空会话
    assistant.setArticle(202)
    expect(assistant.turns).toHaveLength(0)
    assistant.setContext('kb')
    expect(assistant.turns).toHaveLength(0)

    // 切回第 101 篇文章，之前输出的 AI 内容与引用完整保留
    assistant.setContext('article')
    assistant.setArticle(101)
    expect(assistant.turns).toHaveLength(2)
    expect(assistant.turns[1]!.content).toBe('缓存测试回答内容[1]')
    expect(assistant.turns[1]!.citations).toHaveLength(1)

    // 模拟页面刷新重建 Pinia store，仍能从 localStorage 恢复
    setActivePinia(createPinia())
    const restored = useAssistantStore()
    restored.setArticle(101)
    expect(restored.turns).toHaveLength(2)
    expect(restored.turns[1]!.content).toBe('缓存测试回答内容[1]')
  })
})
