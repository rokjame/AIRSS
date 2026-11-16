import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'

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
})
