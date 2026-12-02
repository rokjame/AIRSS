/**
 * AI 助手面板状态。
 *
 * 三上下文切换对应三种提问范围：当前文章、知识库、批量分析。
 * 全场景均走 SSE 流式输出，支持内置生产级 SKILL 手动切换与模型动态切换。
 */

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  api,
  ApiError,
  streamPost,
  type AiSkill,
  type AiStatus,
  type StreamCitation,
} from '@/api'

export type AssistantContext = 'article' | 'kb' | 'batch'
export type BatchAskFilter = 'unread' | 'all' | 'favorite'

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
  model?: string
  skill?: string
}

export interface HighlightRequest {
  text: string
  /** 同一段被反复引用时靠它触发重新定位 */
  nonce: number
}

export interface BatchScopeInput {
  scope?: string
  feedId?: number | null
  category?: string
  articleIds?: number[]
}

const MODEL_STORAGE_KEY = 'airss.assistant.model'
const THREADS_STORAGE_KEY = 'airss.assistant.threads.v1'
const MAX_CACHED_THREADS = 30

const FALLBACK_SKILLS: AiSkill[] = [
  {
    id: 'general_reading',
    name: '通用精读',
    category: 'general',
    tagline: '适合日常资讯、专栏随笔与综合长文',
    description: '先给核心结论，再梳理关键事实依据、结构脉络与信息边界。',
    contexts: ['article', 'kb', 'batch'],
    default_contexts: ['article'],
    output_sections: ['核心结论', '关键要点', '信息边界'],
    quick_prompts: [
      '总结核心结论与关键依据',
      '提取文中最值得关注的数据与事实',
      '指出原文未交代的边界或后续关注点',
    ],
    version: 'skill-general-v1',
  },
  {
    id: 'news_briefing',
    name: '快讯与政策',
    category: 'news',
    tagline: '适合政策通告、监管动态与财经快电',
    description: '直出发布主体、核心举措、量化目标表与未披露细则。',
    contexts: ['article', 'batch', 'kb'],
    default_contexts: [],
    output_sections: ['发布主体', '核心举措', '量化目标表', '未披露事项'],
    quick_prompts: [
      '提取发布主体、核心举措与量化指标',
      '整理政策/快讯中的时间节点与约束目标',
      '列出该简报尚未披露的关键实施细则',
    ],
    version: 'skill-news-v1',
  },
  {
    id: 'batch_intelligence',
    name: '情报聚合',
    category: 'batch',
    tagline: '适合跨多篇订阅资讯的去重归并、趋势与信号提炼',
    description: '按主线事件归并重复报道，输出跨文章共识/分歧与精读排序。',
    contexts: ['batch', 'kb'],
    default_contexts: ['batch'],
    output_sections: ['主线事件归并', '共识与分歧', '信号与精读排序'],
    quick_prompts: [
      '归并这些文章中的重复事件并提炼核心主线',
      '对比不同来源对同一议题的共识与分歧点',
      '按信息增量挑出最值得优先精读的 3 篇文章',
    ],
    version: 'skill-batch-v1',
  },
  {
    id: 'kb_evidence_audit',
    name: '知识库循证',
    category: 'kb',
    tagline: '适合跨文档知识库问答、证据交叉印证与缺口审计',
    description: '逐条对齐跨文档切片来源，核查冲突点并列出资料覆盖盲区。',
    contexts: ['kb'],
    default_contexts: ['kb'],
    output_sections: ['循证结论', '交叉印证与冲突', '资料覆盖盲区'],
    quick_prompts: [
      '综合知识库文档给出带来源编号的完整解答',
      '检查知识库内不同文档对同一概念是否有差异或补充',
      '评估当前知识库还缺少哪类一手资料',
    ],
    version: 'skill-kb-v1',
  },
]

function readSavedModel(): string {
  try {
    return localStorage.getItem(MODEL_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function saveModel(value: string): void {
  try {
    if (value) localStorage.setItem(MODEL_STORAGE_KEY, value)
    else localStorage.removeItem(MODEL_STORAGE_KEY)
  } catch {
    // 忽略无痕模式或受限环境存储异常
  }
}

function buildThreadKey(ctx: AssistantContext, id: number | null): string {
  if (ctx === 'kb') return 'kb'
  if (ctx === 'batch') return 'batch'
  return id != null ? `article:${id}` : 'article:none'
}

function loadThreadsFromStorage(): Record<string, Turn[]> {
  try {
    const raw = localStorage.getItem(THREADS_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as unknown
    if (!parsed || typeof parsed !== 'object') return {}
    const result: Record<string, Turn[]> = {}
    for (const [key, list] of Object.entries(parsed as Record<string, unknown>)) {
      if (!Array.isArray(list) || list.length === 0) continue
      result[key] = list
        .filter((item): item is Turn => Boolean(item && typeof item === 'object'))
        .map((item) => ({
          role: item.role === 'user' ? 'user' : 'assistant',
          content: String(item.content ?? ''),
          citations: Array.isArray(item.citations) ? item.citations : [],
          streaming: false,
          ...(item.model ? { model: String(item.model) } : {}),
          ...(item.skill ? { skill: String(item.skill) } : {}),
        }))
    }
    return result
  } catch {
    return {}
  }
}

function persistThreadsToStorage(cache: Record<string, Turn[]>): void {
  try {
    const compact: Record<string, Turn[]> = {}
    const entries = Object.entries(cache).filter(([, list]) => list.length > 0)
    const trimmed = entries.slice(-MAX_CACHED_THREADS)
    for (const [key, list] of trimmed) {
      compact[key] = list.map((item) => ({
        role: item.role,
        content: item.content,
        citations: item.citations,
        streaming: false,
        ...(item.model ? { model: item.model } : {}),
        ...(item.skill ? { skill: item.skill } : {}),
      }))
    }
    if (Object.keys(compact).length === 0) {
      localStorage.removeItem(THREADS_STORAGE_KEY)
    } else {
      localStorage.setItem(THREADS_STORAGE_KEY, JSON.stringify(compact))
    }
  } catch {
    // 存储配额不足或受限环境时保留内存缓存即可
  }
}

export const useAssistantStore = defineStore('assistant', () => {
  const status = ref<AiStatus>({
    enabled: false,
    supports_embeddings: false,
    target_language: '',
    chat_model: '',
    configured_models: [],
  })
  const context = ref<AssistantContext>('article')
  const articleId = ref<number | null>(null)

  const skills = ref<AiSkill[]>(FALLBACK_SKILLS)
  const defaultSkillByContext = ref<Record<string, string>>({
    article: 'general_reading',
    kb: 'kb_evidence_audit',
    batch: 'batch_intelligence',
  })
  const selectedSkillId = ref<string>('general_reading')

  const selectedModel = ref<string>(readSavedModel())
  const gatewayModels = ref<string[]>([])
  const modelsLoading = ref(false)
  const modelsMessage = ref('')

  const batchFilter = ref<BatchAskFilter>('unread')
  const batchLimit = ref<number>(15)

  const threadCache: Record<string, Turn[]> = loadThreadsFromStorage()
  const activeThreadKey = computed(() => buildThreadKey(context.value, articleId.value))
  const turns = ref<Turn[]>(threadCache[buildThreadKey('article', null)] ?? [])
  const question = ref('')
  const busy = ref(false)
  const error = ref('')

  /** 文章问答的引用：正文组件监听它来滚动并高亮被引用的段落 */
  const highlight = ref<HighlightRequest | null>(null)
  /** 知识库引用：AI 页监听它来展开对应文档并定位片段 */
  const kbFocus = ref<{ documentId: number; seq: number; nonce: number } | null>(null)
  /** 批量分析引用：阅读页监听它打开对应文章 */
  const articleFocus = ref<{ articleId: number; nonce: number } | null>(null)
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

  const contextSkills = computed(() =>
    skills.value.filter((item) => item.contexts.includes(context.value)),
  )

  const activeSkill = computed(
    () =>
      contextSkills.value.find((item) => item.id === selectedSkillId.value) ??
      contextSkills.value[0] ??
      skills.value[0]!,
  )

  const availableModels = computed(() => {
    const merged: string[] = []
    for (const candidate of [
      selectedModel.value,
      status.value.chat_model ?? '',
      ...(status.value.configured_models ?? []),
      ...gatewayModels.value,
    ]) {
      const cleaned = candidate.trim()
      if (cleaned && !merged.includes(cleaned)) merged.push(cleaned)
    }
    return merged
  })

  const activeModel = computed(() => selectedModel.value.trim() || status.value.chat_model || '')

  async function loadStatus(): Promise<void> {
    try {
      status.value = await api.aiStatus()
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) return
      status.value = {
        enabled: false,
        supports_embeddings: false,
        target_language: '',
        chat_model: '',
        configured_models: [],
      }
      return
    }
    try {
      const res = await api.aiSkills()
      if (Array.isArray(res?.skills) && res.skills.length > 0) {
        skills.value = res.skills
        if (res.default_by_context) defaultSkillByContext.value = res.default_by_context
        ensureCompatibleSkill(context.value)
      }
    } catch {
      // 回落内置默认 SKILL 列表
    }
  }

  async function loadModels(refresh = false): Promise<void> {
    if (!status.value.enabled || modelsLoading.value) return
    modelsLoading.value = true
    modelsMessage.value = ''
    try {
      const res = await api.aiSwitchModels(refresh)
      if (Array.isArray(res.gateway_models) && res.gateway_models.length > 0) {
        gatewayModels.value = res.gateway_models
      } else if (Array.isArray(res.models) && res.models.length > 0) {
        gatewayModels.value = res.models
      }
      if (res.message) modelsMessage.value = res.message
    } catch (exc) {
      modelsMessage.value = exc instanceof ApiError ? exc.message : '获取模型列表失败'
    } finally {
      modelsLoading.value = false
    }
  }

  function ensureCompatibleSkill(ctx: AssistantContext): void {
    const allowed = skills.value.filter((item) => item.contexts.includes(ctx))
    if (allowed.some((item) => item.id === selectedSkillId.value)) return
    const preferred = defaultSkillByContext.value[ctx]
    selectedSkillId.value =
      allowed.find((item) => item.id === preferred)?.id ?? allowed[0]?.id ?? 'general_reading'
  }

  function setSkill(id: string): void {
    if (skills.value.some((item) => item.id === id)) {
      selectedSkillId.value = id
    }
  }

  function setModel(name: string): void {
    const cleaned = name.trim()
    selectedModel.value = cleaned
    saveModel(cleaned)
  }

  function activateThread(key: string): void {
    const existing = threadCache[key]
    if (existing) {
      // 刷新 LRU 顺序：把最近访问的会话挪到末尾
      delete threadCache[key]
      threadCache[key] = existing
      turns.value = existing
    } else {
      turns.value = []
    }
  }

  function setContext(next: AssistantContext): void {
    if (context.value === next) return
    context.value = next
    ensureCompatibleSkill(next)
    activateThread(buildThreadKey(next, articleId.value))
    error.value = ''
  }

  function setArticle(id: number | null): void {
    if (articleId.value === id) return
    articleId.value = id
    // 换文章后上一轮的引用位置不再有意义
    highlight.value = null
    if (context.value === 'article') {
      activateThread(buildThreadKey('article', id))
      error.value = ''
    }
  }

  function history(): { role: string; content: string }[] {
    return turns.value
      .filter((turn) => !turn.streaming)
      .map((turn) => ({ role: turn.role, content: turn.content }))
  }

  async function ask(batchOptions: BatchScopeInput = {}): Promise<void> {
    const text = question.value.trim()
    if (!text || busy.value) return

    const skillId = activeSkill.value?.id ?? selectedSkillId.value
    const modelOverride = selectedModel.value.trim()
    const initialModel = modelOverride || status.value.chat_model || ''
    const targetKey = activeThreadKey.value
    const targetTurns = turns.value
    threadCache[targetKey] = targetTurns

    const userTurn: Turn = { role: 'user', content: text, citations: [] }
    const assistantTurn: Turn = {
      role: 'assistant',
      content: '',
      citations: [],
      streaming: true,
      ...(initialModel ? { model: initialModel } : {}),
      ...(activeSkill.value?.name ? { skill: activeSkill.value.name } : {}),
    }
    const before = history()
    targetTurns.push(userTurn, assistantTurn)
    persistThreadsToStorage(threadCache)
    question.value = ''
    busy.value = true
    error.value = ''

    try {
      if (context.value === 'kb') {
        await runStreamAsk(
          '/api/kb/ask/stream',
          {
            question: text,
            history: before,
            skill: skillId,
            model: modelOverride,
          },
          assistantTurn,
          (items) =>
            items.map((item) => ({
              index: item.index,
              label: `${item.document_title || '文档'} · ${(item.seq ?? 0) + 1}`,
              articleId: item.article_id ?? null,
              documentId: item.document_id ?? null,
              text: item.text,
              ...(item.seq !== undefined ? { seq: item.seq } : {}),
            })),
        )
      } else if (context.value === 'article' && articleId.value != null) {
        const currentArticleId = articleId.value
        await runStreamAsk(
          `/api/ai/articles/${currentArticleId}/ask/stream`,
          {
            question: text,
            history: before,
            skill: skillId,
            model: modelOverride,
          },
          assistantTurn,
          (items) =>
            items.map((item) => ({
              index: item.index,
              label: `[${item.index}]`,
              articleId: currentArticleId,
              documentId: null,
              text: item.text,
            })),
        )
      } else {
        await runStreamAsk(
          '/api/ai/batch/ask/stream',
          {
            question: text,
            history: before,
            scope: batchOptions.scope ?? 'all',
            feed_id: batchOptions.feedId ?? null,
            category: batchOptions.category ?? '',
            filter: batchFilter.value,
            limit: batchLimit.value,
            article_ids: batchOptions.articleIds?.length ? batchOptions.articleIds : undefined,
            skill: skillId,
            model: modelOverride,
          },
          assistantTurn,
          (items) =>
            items.map((item) => ({
              index: item.index,
              label: item.title ? `[${item.index}] ${item.title}` : `[${item.index}]`,
              articleId: item.article_id ?? null,
              documentId: null,
              text: item.text,
            })),
        )
      }
    } catch (exc) {
      assistantTurn.streaming = false
      assistantTurn.content = ''
      const filtered = targetTurns.filter((turn) => turn !== assistantTurn && turn !== userTurn)
      targetTurns.splice(0, targetTurns.length, ...filtered)
      persistThreadsToStorage(threadCache)
      question.value = text
      error.value = exc instanceof ApiError ? exc.message : '提问失败'
    } finally {
      busy.value = false
      handle = null
      activeFinish = null
    }
  }

  /** 统一的 SSE 流式问答执行器，同时支撑单篇、知识库与批量分析。 */
  function runStreamAsk(
    path: string,
    payload: Record<string, unknown>,
    turn: Turn,
    mapCitations: (items: StreamCitation[]) => CitationRef[],
  ): Promise<void> {
    return new Promise((resolve) => {
      let settled = false
      let buffered = ''
      let rafId: number | null = null

      const flushAll = (): void => {
        if (rafId !== null && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(rafId)
          rafId = null
        }
        if (buffered) {
          turn.content += buffered
          buffered = ''
        }
      }

      const pump = (): void => {
        rafId = null
        if (!buffered) return
        // 按队列长度自适应步长：突发大块时平滑逐帧展开，同时保证不积压延迟
        const step = Math.max(4, Math.ceil(buffered.length / 6))
        turn.content += buffered.slice(0, step)
        buffered = buffered.slice(step)
        if (buffered && !settled && typeof requestAnimationFrame === 'function') {
          rafId = requestAnimationFrame(pump)
        }
      }

      const finish = (): void => {
        if (settled) return
        settled = true
        flushAll()
        turn.streaming = false
        activeFinish = null
        persistThreadsToStorage(threadCache)
        resolve()
      }
      activeFinish = finish

      handle = streamPost(path, payload, {
        onMeta: (meta) => {
          if (meta.model) turn.model = meta.model
        },
        onChunk: (piece) => {
          if (typeof requestAnimationFrame !== 'function') {
            turn.content += piece
            return
          }
          buffered += piece
          if (rafId === null) {
            rafId = requestAnimationFrame(pump)
          }
        },
        onCitations: (items) => {
          turn.citations = mapCitations(items)
        },
        onError: (message) => {
          flushAll()
          if (!turn.content) turn.content = message
          finish()
        },
        onDone: finish,
      })
    })
  }

  /**
   * 点引用：文章问答回到正文对应段落并高亮，知识库问答在 AI 页展开
   * 那份文档定位到片段，批量分析通知阅读页打开对应文章。
   */
  function followCitation(cite: CitationRef): void {
    citationNonce += 1
    if (cite.documentId != null) {
      kbFocus.value = { documentId: cite.documentId, seq: cite.seq ?? 0, nonce: citationNonce }
      return
    }
    if (context.value === 'batch' && cite.articleId != null) {
      articleFocus.value = { articleId: cite.articleId, nonce: citationNonce }
      return
    }
    if (cite.text) highlight.value = { text: cite.text, nonce: citationNonce }
  }

  function followCitationIndex(turn: Turn, index: number): void {
    const found = turn.citations.find((item) => item.index === index)
    if (found) followCitation(found)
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
    const key = activeThreadKey.value
    delete threadCache[key]
    turns.value = []
    persistThreadsToStorage(threadCache)
    question.value = ''
    error.value = ''
    highlight.value = null
    kbFocus.value = null
    articleFocus.value = null
  }

  return {
    status,
    context,
    articleId,
    skills,
    selectedSkillId,
    contextSkills,
    activeSkill,
    selectedModel,
    activeModel,
    availableModels,
    gatewayModels,
    modelsLoading,
    modelsMessage,
    batchFilter,
    batchLimit,
    turns,
    question,
    busy,
    error,
    highlight,
    kbFocus,
    articleFocus,
    enabled,
    canAsk,
    contextLabel,
    loadStatus,
    loadModels,
    setSkill,
    setModel,
    setContext,
    setArticle,
    ask,
    followCitation,
    followCitationIndex,
    summarizeStream,
    stopStream,
    reset,
  }
})
