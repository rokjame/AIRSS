/**
 * AI 助手面板状态。
 *
 * 三上下文切换对应三种提问范围：当前文章、知识库、批量分析。
 * 切换时必须清空对话历史——上一篇文章的历史留在 prompt 里，
 * 模型会引用它，用户看到的就是"答非所问"。
 */

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { api, ApiError, streamPost, type AiStatus, type KbAnswer } from '@/api'

export type AssistantContext = 'article' | 'kb' | 'batch'

export interface CitationRef {
  index: number
  label: string
  articleId: number | null
  documentId: number | null
  /** 文章问答里被引用的正文片段，用来在正文里定位 */
  text?: string
  /** 知识库引用所在的片段序号 */
  seq?: number
}

export interface Turn {
  role: 'user' | 'assistant'
  content: string
  citations: CitationRef[]
  streaming?: boolean
}

export interface HighlightRequest {
  text: string
  /** 同一段被反复引用时靠它触发重新定位 */
  nonce: number
}

export const useAssistantStore = defineStore('assistant', () => {
  const status = ref<AiStatus>({ enabled: false, supports_embeddings: false, target_language: '' })
  const context = ref<AssistantContext>('article')
  const articleId = ref<number | null>(null)

  const turns = ref<Turn[]>([])
  const question = ref('')
  const busy = ref(false)
  const error = ref('')

  /** 文章问答的引用：正文组件监听它来滚动并高亮被引用的段落 */
  const highlight = ref<HighlightRequest | null>(null)
  /** 知识库引用：AI 页监听它来展开对应文档并定位片段 */
  const kbFocus = ref<{ documentId: number; seq: number; nonce: number } | null>(null)
  let citationNonce = 0

  let handle: { stop: () => void } | null = null
  /** 停止流时也要让等待中的 ask() 结束，否则 busy 永远挂着 */
  let activeFinish: (() => void) | null = null

  const enabled = computed(() => status.value.enabled)
  const canAsk = computed(() => {
    if (!enabled.value || busy.value) return false
    if (!question.value.trim()) return false
    return context.value !== 'article' || articleId.value != null
  })

  const contextLabel = computed(() => {
    if (context.value === 'kb') return '知识库'
    if (context.value === 'batch') return '批量分析'
    return '当前文章'
  })

  async function loadStatus(): Promise<void> {
    try {
      status.value = await api.aiStatus()
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) return
      status.value = { enabled: false, supports_embeddings: false, target_language: '' }
    }
  }

  function setContext(next: AssistantContext): void {
    if (context.value === next) return
    context.value = next
    // 换范围就换话题，沿用旧历史只会让回答夹带上一次的内容
    turns.value = []
    error.value = ''
  }

  function setArticle(id: number | null): void {
    if (articleId.value === id) return
    articleId.value = id
    // 换文章后上一轮的引用位置不再有意义
    highlight.value = null
    if (context.value === 'article') turns.value = []
  }

  function history(): { role: string; content: string }[] {
    return turns.value
      .filter((turn) => !turn.streaming)
      .map((turn) => ({ role: turn.role, content: turn.content }))
  }

  async function ask(): Promise<void> {
    const text = question.value.trim()
    if (!text || busy.value) return

    const userTurn: Turn = { role: 'user', content: text, citations: [] }
    const assistantTurn: Turn = { role: 'assistant', content: '', citations: [], streaming: true }
    const before = history()
    turns.value.push(userTurn, assistantTurn)
    question.value = ''
    busy.value = true
    error.value = ''

    try {
      if (context.value === 'kb') {
        const result: KbAnswer = await api.kbAsk(text, before)
        applyKbAnswer(result, assistantTurn)
      } else if (context.value === 'article' && articleId.value != null) {
        await askArticleStream(articleId.value, text, before, assistantTurn)
      } else {
        // 批量分析没有单篇上下文，走知识库式提问即可
        const result = await api.kbAsk(text, before)
        applyKbAnswer(result, assistantTurn)
      }
    } catch (exc) {
      assistantTurn.streaming = false
      assistantTurn.content = ''
      turns.value = turns.value.filter((turn) => turn !== assistantTurn && turn !== userTurn)
      question.value = text
      error.value = exc instanceof ApiError ? exc.message : '提问失败'
    } finally {
      busy.value = false
      handle = null
      activeFinish = null
    }
  }

  /**
   * 单篇问答走 SSE：长回答边出边读，用户不必盯着空白等十几秒。
   *
   * 出错时服务端已经把这个对话轮次建好了，只能把内容换成提示语，
   * 不能像非流式那样整轮回滚——回滚会让已经显示的字突然消失。
   */
  function askArticleStream(
    id: number,
    questionText: string,
    history: { role: string; content: string }[],
    turn: Turn,
  ): Promise<void> {
    return new Promise((resolve) => {
      let settled = false
      const finish = (): void => {
        if (settled) return
        settled = true
        turn.streaming = false
        activeFinish = null
        resolve()
      }
      activeFinish = finish

      handle = streamPost(
        `/api/ai/articles/${id}/ask/stream`,
        { question: questionText, history },
        {
          onChunk: (piece) => {
            turn.content += piece
          },
          onCitations: (items) => {
            turn.citations = items.map((item) => ({
              index: item.index,
              label: `[${item.index}]`,
              articleId: id,
              documentId: null,
              text: item.text,
            }))
          },
          onError: (message) => {
            if (!turn.content) turn.content = message
            finish()
          },
          onDone: finish,
        },
      )
    })
  }

  function applyKbAnswer(result: KbAnswer, turn: Turn): void {
    turn.streaming = false
    if (!result.enabled) {
      turn.content = result.reason || '本实例还没有配置向量模型。'
      return
    }
    turn.content = result.answer
    turn.citations = result.citations.map((item) => ({
      index: item.index,
      label: `${item.document_title} · ${item.seq + 1}`,
      articleId: item.article_id,
      documentId: item.document_id,
      text: item.text,
      seq: item.seq,
    }))
  }

  /**
   * 点引用：文章问答回到正文对应段落并高亮，知识库问答在 AI 页展开
   * 那份文档定位到片段。两处都只发信号，滚动与高亮由所在视图做。
   */
  function followCitation(cite: CitationRef): void {
    citationNonce += 1
    if (cite.documentId != null) {
      kbFocus.value = { documentId: cite.documentId, seq: cite.seq ?? 0, nonce: citationNonce }
      return
    }
    if (cite.text) highlight.value = { text: cite.text, nonce: citationNonce }
  }

  /** 流式摘要：结果直接交给调用方展示，不进对话列表 */
  function summarizeStream(
    id: number,
    handlers: { onChunk: (text: string) => void; onDone: (text: string) => void; onError: (message: string) => void },
  ): { stop: () => void } {
    let acc = ''
    handle = streamPost(
      `/api/ai/articles/${id}/summary/stream`,
      { detailed: false, refresh: false },
      {
        onChunk: (chunk) => {
          acc += chunk
          handlers.onChunk(chunk)
        },
        onError: handlers.onError,
        onDone: () => handlers.onDone(acc),
      },
    )
    return { stop: () => handle?.stop() }
  }

  function stopStream(): void {
    handle?.stop()
    handle = null
    // 中途停掉时浏览器不会再触发 onDone，必须自己把等待中的 ask() 收尾
    activeFinish?.()
    activeFinish = null
    busy.value = false
    const last = turns.value[turns.value.length - 1]
    if (last?.streaming) last.streaming = false
  }

  function reset(): void {
    stopStream()
    turns.value = []
    question.value = ''
    error.value = ''
    highlight.value = null
    kbFocus.value = null
  }

  return {
    status,
    context,
    articleId,
    turns,
    question,
    busy,
    error,
    highlight,
    kbFocus,
    enabled,
    canAsk,
    contextLabel,
    loadStatus,
    setContext,
    setArticle,
    ask,
    followCitation,
    summarizeStream,
    stopStream,
    reset,
  }
})
