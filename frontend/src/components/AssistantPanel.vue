<script setup lang="ts">
/**
 * AIRSS 智能伴读与情报分析工作台。
 *
 * 极简编辑台构图：
 * - 顶栏：品牌标识 + 清空/收起操作
 * - 上下文导航：三模式胶囊切换 + 轻量单行上下文指示
 * - 对话流：开放式编辑台排版（无冗余外框），实时流式 Markdown + 行内溯源角标
 * - 底部统一输入舱：整合 SKILL 切换、模型切换与流式发送控制
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Popover as APopover, Tooltip as ATooltip, message } from 'ant-design-vue'
import {
  ArrowRightOutlined,
  BookOutlined,
  CheckOutlined,
  ClearOutlined,
  CopyOutlined,
  DownOutlined,
  PauseOutlined,
  ReloadOutlined,
  RightOutlined,
  SlidersOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue'

import AssistantMarkdown from '@/components/AssistantMarkdown.vue'
import AssistantSparkArt from '@/components/illustrations/AssistantSparkArt.vue'
import {
  useAssistantStore,
  type AssistantContext,
  type BatchAskFilter,
  type Turn,
} from '@/stores/assistant'
import { useFeedStore } from '@/stores/feed'
import { useUiStore } from '@/stores/ui'

const router = useRouter()
const assistant = useAssistantStore()
const feeds = useFeedStore()
const ui = useUiStore()

const contexts: { key: AssistantContext; label: string }[] = [
  { key: 'article', label: '当前文章' },
  { key: 'kb', label: '知识库' },
  { key: 'batch', label: '批量分析' },
]

const batchFilters: { key: BatchAskFilter; label: string }[] = [
  { key: 'unread', label: '未读' },
  { key: 'all', label: '全部' },
  { key: 'favorite', label: '收藏' },
]

const scroller = ref<HTMLElement | null>(null)
const skillOpen = ref(false)
const modelOpen = ref(false)
const customModelInput = ref('')
const waitSeconds = ref(0)
let waitTimer: number | null = null

const openTitle = computed(() => {
  if (assistant.articleId == null) return ''
  return feeds.articles.find((item) => item.id === assistant.articleId)?.title ?? ''
})

const shortModelLabel = computed(() => {
  const full = assistant.activeModel
  if (!full) return assistant.enabled ? '默认模型' : '未配置模型'
  const parts = full.split('/')
  return parts[parts.length - 1] || full
})

const quickPrompts = computed(() => {
  const list = assistant.activeSkill?.quick_prompts ?? []
  if (list.length > 0) return list
  return ['总结核心结论与关键依据', '提取关键数据与事实支撑', '指出原文尚未交代的信息边界']
})

const batchScopeLabel = computed(() => {
  if (feeds.scope === 'feed') {
    return feeds.currentFeed?.custom_title || feeds.currentFeed?.feed.title || '当前订阅'
  }
  if (feeds.scope === 'category') return feeds.category || '当前分类'
  return '全部订阅'
})

function buildBatchOptions() {
  return {
    scope: feeds.scope,
    feedId: feeds.feedId,
    category: feeds.category,
  }
}

async function submit(): Promise<void> {
  await assistant.ask(assistant.context === 'batch' ? buildBatchOptions() : {})
  scrollToBottom()
}

function sendQuickPrompt(prompt: string): void {
  assistant.question = prompt
  void submit()
}

function selectSkill(id: string): void {
  assistant.setSkill(id)
  skillOpen.value = false
}

function selectModel(name: string): void {
  assistant.setModel(name)
  modelOpen.value = false
}

function applyCustomModel(): void {
  const cleaned = customModelInput.value.trim()
  if (!cleaned) return
  assistant.setModel(cleaned)
  customModelInput.value = ''
  modelOpen.value = false
}

function handleModelOpenChange(open: boolean): void {
  modelOpen.value = open
  if (open && assistant.enabled && assistant.gatewayModels.length === 0) {
    void assistant.loadModels(true)
  }
}

function copyTurn(turn: Turn): void {
  if (!turn.content) return
  void navigator.clipboard?.writeText(turn.content).then(() => {
    message.success('已复制 Markdown 原文')
  })
}

function goSettings(): void {
  void router?.push('/settings?tab=ai-config')
}

function scrollToBottom(): void {
  queueMicrotask(() => {
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
  })
}

onMounted(() => {
  if (!assistant.enabled) {
    void assistant.loadStatus()
  }
})

onBeforeUnmount(() => {
  if (waitTimer !== null) {
    window.clearInterval(waitTimer)
    waitTimer = null
  }
})

watch(
  () => assistant.busy,
  (isBusy) => {
    if (waitTimer !== null) {
      window.clearInterval(waitTimer)
      waitTimer = null
    }
    if (isBusy) {
      waitSeconds.value = 0
      waitTimer = window.setInterval(() => {
        waitSeconds.value += 1
      }, 1000)
    } else {
      waitSeconds.value = 0
    }
  },
)

watch(
  () => assistant.turns.length,
  async () => {
    await nextTick()
    scrollToBottom()
  },
)

watch(
  () => assistant.turns[assistant.turns.length - 1]?.content.length,
  () => {
    if (!scroller.value || !assistant.busy) return
    const el = scroller.value
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) {
      el.scrollTop = el.scrollHeight
    }
  },
)
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)]" data-testid="assistant">
    <!-- 极简顶栏 -->
    <div class="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 glass-header">
      <div class="flex items-center gap-2.5 min-w-0">
        <div class="size-7 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] border border-[var(--primary-color)]/20 flex items-center justify-center shrink-0 shadow-2xs">
          <AssistantSparkArt :size="15" />
        </div>
        <span class="text-[13px] font-bold tracking-tight text-[var(--text-primary)] truncate">AI 助手</span>
      </div>

      <div class="flex items-center gap-1 shrink-0">
        <a-tooltip v-if="assistant.turns.length > 0" title="清空对话历史">
          <button
            type="button"
            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-rose-500 hover:bg-[var(--bg-surface-raised)] transition-colors cursor-pointer"
            aria-label="清空对话历史"
            @click="assistant.reset()"
          >
            <ClearOutlined />
          </button>
        </a-tooltip>
        <a-tooltip title="收起助手">
          <button
            type="button"
            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-raised)] transition-colors cursor-pointer"
            aria-label="收起助手"
            @click="ui.toggleRight()"
          >
            <RightOutlined />
          </button>
        </a-tooltip>
      </div>
    </div>

    <!-- 工作区导航与单行上下文提示（无多余边框堆叠） -->
    <div class="px-3.5 pt-3 pb-2 shrink-0 space-y-2 border-b border-[var(--border-subtle)]/70">
      <div class="grid grid-cols-3 gap-1 p-0.5 rounded-xl bg-[var(--bg-surface-sunken)] text-xs">
        <button
          v-for="item in contexts"
          :key="item.key"
          type="button"
          class="px-2 py-1.5 rounded-[10px] font-semibold spring-transition cursor-pointer text-xs text-center truncate"
          :class="
            assistant.context === item.key
              ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-2xs'
              : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
          "
          :data-testid="`context-${item.key}`"
          @click="assistant.setContext(item.key)"
        >
          {{ item.label }}
        </button>
      </div>

      <a-tooltip v-if="assistant.context === 'article'" :title="openTitle || '尚未打开任何文章'">
        <div class="flex items-center gap-1.5 px-1 text-[11px] text-[var(--text-muted)]">
          <BookOutlined class="text-[var(--primary-color)] shrink-0 text-[11px]" />
          <span class="truncate">{{ openTitle || '尚未打开任何文章' }}</span>
        </div>
      </a-tooltip>

      <div
        v-else-if="assistant.context === 'kb'"
        class="flex items-center justify-between gap-2 px-1 text-[11px] text-[var(--text-muted)]"
      >
        <span class="truncate">跨文档语义检索与溯源问答</span>
        <span
          class="shrink-0 font-semibold"
          :class="assistant.status.supports_embeddings ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'"
        >
          {{ assistant.status.supports_embeddings ? '向量已就绪' : '未配向量模型' }}
        </span>
      </div>

      <div
        v-else
        class="flex items-center justify-between gap-2 px-1 text-[11px] text-[var(--text-muted)]"
      >
        <span class="truncate">{{ batchScopeLabel }} · 前 {{ assistant.batchLimit }} 篇</span>
        <div class="flex items-center gap-1 shrink-0">
          <button
            v-for="flt in batchFilters"
            :key="flt.key"
            type="button"
            class="rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold cursor-pointer transition-colors"
            :class="
              assistant.batchFilter === flt.key
                ? 'bg-[var(--primary-color)]/12 text-[var(--primary-color)]'
                : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
            "
            @click="assistant.batchFilter = flt.key"
          >
            {{ flt.label }}
          </button>
        </div>
      </div>
    </div>

    <!-- 对话信息流 -->
    <div ref="scroller" class="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-4">
      <!-- 未配置 AI 引导 -->
      <div
        v-if="!assistant.enabled"
        class="py-10 px-4 text-center space-y-2.5"
      >
        <div class="mx-auto flex size-12 items-center justify-center rounded-2xl bg-[var(--bg-surface-sunken)]">
          <AssistantSparkArt :size="28" />
        </div>
        <p class="text-[13px] font-bold text-[var(--text-primary)]">还没有配置 AI 服务</p>
        <p class="text-xs text-[var(--text-muted)] leading-relaxed">
          基础 RSS 订阅阅读不受影响，接入模型后即可使用伴读与 SKILL 分析
        </p>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-full bg-[var(--primary-color)]/10 px-3.5 py-1.5 text-xs font-semibold text-[var(--primary-color)] hover:bg-[var(--primary-color)]/16 transition-colors cursor-pointer"
          @click="goSettings"
        >
          <span>前往设置接入</span>
          <ArrowRightOutlined class="text-[10px]" />
        </button>
      </div>

      <!-- 空会话：当前 SKILL 导览与场景推荐提问 -->
      <div v-else-if="assistant.turns.length === 0" class="space-y-4 pt-1">
        <div class="space-y-1.5 px-0.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[13px] font-bold text-[var(--text-primary)]">
              {{ assistant.activeSkill?.name || '通用精读' }}
            </span>
            <span class="text-[10.5px] font-mono text-[var(--text-muted)]">
              {{ assistant.activeSkill?.output_sections.join(' · ') }}
            </span>
          </div>
          <p class="text-xs leading-relaxed text-[var(--text-secondary)]">
            {{ assistant.activeSkill?.description }}
          </p>
        </div>

        <div class="space-y-1.5">
          <button
            v-for="prompt in quickPrompts"
            :key="prompt"
            type="button"
            class="group w-full flex items-center justify-between gap-2 text-left px-3.5 py-2.5 rounded-xl bg-[var(--bg-surface-sunken)]/70 hover:bg-[var(--bg-surface-sunken)] text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] spring-transition cursor-pointer"
            @click="sendQuickPrompt(prompt)"
          >
            <span class="leading-snug">{{ prompt }}</span>
            <ArrowRightOutlined class="text-[10px] text-[var(--text-muted)] opacity-0 group-hover:opacity-100 transition-opacity shrink-0" />
          </button>
        </div>
      </div>

      <!-- 对话轮次 -->
      <div v-for="(turn, index) in assistant.turns" :key="index">
        <!-- 用户提问 -->
        <div v-if="turn.role === 'user'" class="flex justify-end">
          <div class="max-w-[88%] rounded-2xl rounded-tr-sm bg-[var(--primary-color)]/12 px-3.5 py-2 text-[13px] leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap break-words">
            {{ turn.content }}
          </div>
        </div>

        <!-- 助手回答：开放式编辑台排版 -->
        <div v-else class="space-y-2">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5 min-w-0">
              <span class="size-1.5 rounded-full bg-[var(--primary-color)] shrink-0" :class="turn.streaming ? 'ds-loading' : ''" />
              <span class="text-[11px] font-semibold text-[var(--text-secondary)] truncate">
                {{ turn.skill || assistant.activeSkill?.name || 'Copilot' }}
              </span>
              <span v-if="turn.model" class="text-[10.5px] font-mono text-[var(--text-muted)] truncate max-w-[150px]">
                · {{ turn.model }}
              </span>
            </div>

            <button
              v-if="turn.content && !turn.streaming"
              type="button"
              class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-[var(--text-muted)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer transition-colors shrink-0"
              title="复制 Markdown 原文"
              @click="copyTurn(turn)"
            >
              <CopyOutlined />
              <span>复制</span>
            </button>
          </div>

          <div v-if="!turn.content && turn.streaming" class="py-1 text-xs text-[var(--text-muted)]">
            <span class="ds-loading">
              正在等待模型首字响应{{ waitSeconds > 0 ? `（已等待 ${waitSeconds}s）` : '…' }}
            </span>
          </div>
          <AssistantMarkdown
            v-else
            :content="turn.content"
            :streaming="Boolean(turn.streaming)"
            :cited-indices="turn.citations.map((c) => c.index)"
            @cite="(idx) => assistant.followCitationIndex(turn, idx)"
          />

          <div v-if="turn.citations.length > 0" class="pt-1 flex flex-wrap gap-1.5">
            <button
              v-for="cite in turn.citations"
              :key="cite.index"
              type="button"
              class="inline-flex items-center gap-1 max-w-full rounded-lg bg-[var(--bg-surface-sunken)] hover:bg-[var(--primary-color)]/10 px-2 py-1 text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--primary-color)] transition-colors cursor-pointer"
              data-testid="citation"
              @click="assistant.followCitation(cite)"
            >
              <span class="truncate">{{ cite.label }}</span>
            </button>
          </div>
        </div>
      </div>

      <div v-if="assistant.error" class="text-xs text-rose-500 p-3 bg-rose-500/10 rounded-xl">
        {{ assistant.error }}
      </div>
    </div>

    <!-- 底部统一输入舱：整合输入框、SKILL 切换、模型切换与发送 -->
    <form class="shrink-0 px-3 pb-3 pt-1.5 bg-[var(--bg-surface)]" @submit.prevent="submit">
      <div class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-2 shadow-2xs space-y-2">
        <textarea
          v-model="assistant.question"
          rows="2"
          class="w-full min-h-[40px] max-h-32 resize-none rounded-2xl border-0 bg-transparent px-2 py-1 text-[13px] text-[var(--text-primary)] outline-none focus:outline-none focus:ring-2 focus:ring-[var(--primary-color)]/20 placeholder:text-[var(--text-muted)]"
          :placeholder="`以「${assistant.activeSkill?.name || '通用精读'}」提问… (Enter 发送)`"
          data-testid="assistant-input"
          @keydown.enter.exact.prevent="submit"
        />

        <div class="flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]/70">
          <!-- 左侧：SKILL 与模型切换胶囊 -->
          <div class="flex items-center gap-1 min-w-0">
            <a-popover
              :open="skillOpen"
              trigger="click"
              placement="topLeft"
              @open-change="(v: boolean) => (skillOpen = v)"
            >
              <template #content>
                <div class="w-80 space-y-2.5 text-xs">
                  <div class="flex items-center justify-between">
                    <div>
                      <div class="font-bold text-[var(--text-primary)]">切换分析 SKILL</div>
                      <div class="text-[10.5px] text-[var(--text-muted)]">针对不同数据形态切换专业分析框架</div>
                    </div>
                    <span class="rounded-full bg-[var(--bg-surface-sunken)] px-2 py-0.5 text-[10px] font-mono text-[var(--text-muted)]">
                      {{ assistant.contextSkills.length }} 个
                    </span>
                  </div>
                  <div class="max-h-72 overflow-y-auto space-y-1.5 pr-0.5">
                    <button
                      v-for="skill in assistant.contextSkills"
                      :key="skill.id"
                      type="button"
                      class="w-full rounded-xl border p-2.5 text-left spring-transition cursor-pointer"
                      :class="
                        assistant.activeSkill?.id === skill.id
                          ? 'border-[var(--primary-color)]/45 bg-[var(--primary-color)]/8'
                          : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] hover:border-[var(--primary-color)]/30'
                      "
                      :data-testid="`skill-option-${skill.id}`"
                      @click="selectSkill(skill.id)"
                    >
                      <div class="flex items-center justify-between gap-2">
                        <span class="font-bold text-[var(--text-primary)] text-xs">{{ skill.name }}</span>
                        <CheckOutlined
                          v-if="assistant.activeSkill?.id === skill.id"
                          class="text-[11px] text-[var(--primary-color)] shrink-0"
                        />
                      </div>
                      <div class="mt-0.5 text-[11px] text-[var(--text-secondary)] leading-snug">
                        {{ skill.description }}
                      </div>
                      <div class="mt-1.5 flex flex-wrap gap-1">
                        <span
                          v-for="sec in skill.output_sections"
                          :key="sec"
                          class="rounded-md bg-[var(--bg-surface-sunken)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]"
                        >
                          {{ sec }}
                        </span>
                      </div>
                    </button>
                  </div>
                </div>
              </template>

              <button
                type="button"
                class="inline-flex items-center gap-1 h-7 px-2 rounded-lg bg-[var(--bg-surface-sunken)] hover:bg-[var(--primary-color)]/10 text-[11px] font-semibold text-[var(--text-secondary)] hover:text-[var(--primary-color)] transition-colors cursor-pointer shrink-0"
                data-testid="skill-switcher"
                title="切换分析 SKILL"
              >
                <SlidersOutlined class="text-[10px] text-[var(--primary-color)]" />
                <span>{{ assistant.activeSkill?.name || '通用精读' }}</span>
                <DownOutlined class="text-[9px] opacity-60" />
              </button>
            </a-popover>

            <a-popover
              :open="modelOpen"
              trigger="click"
              placement="topLeft"
              @open-change="handleModelOpenChange"
            >
              <template #content>
                <div class="w-64 space-y-2.5 text-xs">
                  <div class="flex items-center justify-between">
                    <span class="font-bold text-[var(--text-primary)]">切换推理模型</span>
                    <button
                      type="button"
                      class="inline-flex items-center gap-1 rounded-lg px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:bg-[var(--bg-surface-sunken)] cursor-pointer transition-colors"
                      :disabled="assistant.modelsLoading"
                      @click="assistant.loadModels(true)"
                    >
                      <ReloadOutlined :spin="assistant.modelsLoading" />
                      <span>刷新</span>
                    </button>
                  </div>

                  <div class="max-h-48 overflow-y-auto space-y-1 pr-0.5">
                    <button
                      type="button"
                      class="w-full flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors cursor-pointer"
                      :class="
                        !assistant.selectedModel
                          ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold'
                          : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)]'
                      "
                      @click="selectModel('')"
                    >
                      <span class="truncate">跟随默认 ({{ assistant.status.chat_model || '系统配置' }})</span>
                      <CheckOutlined v-if="!assistant.selectedModel" class="shrink-0 text-[11px]" />
                    </button>
                    <button
                      v-for="name in assistant.availableModels"
                      :key="name"
                      type="button"
                      class="w-full flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left font-mono text-[11px] transition-colors cursor-pointer"
                      :class="
                        assistant.selectedModel === name
                          ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold'
                          : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)]'
                      "
                      :data-testid="`model-option-${name}`"
                      @click="selectModel(name)"
                    >
                      <span class="truncate">{{ name }}</span>
                      <CheckOutlined v-if="assistant.selectedModel === name" class="shrink-0 text-[11px]" />
                    </button>
                  </div>

                  <div class="flex items-center gap-1.5 pt-1 border-t border-[var(--border-subtle)]">
                    <input
                      v-model="customModelInput"
                      type="text"
                      class="min-w-0 flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-2.5 py-1 text-[11px] font-mono text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)]"
                      placeholder="手动输入模型 ID…"
                      @keydown.enter.prevent="applyCustomModel"
                    />
                    <button
                      type="button"
                      class="rounded-lg bg-[var(--primary-color)] px-2.5 py-1 text-[11px] font-semibold text-white hover:opacity-90 cursor-pointer shrink-0"
                      @click="applyCustomModel"
                    >
                      应用
                    </button>
                  </div>

                  <div v-if="assistant.modelsMessage" class="text-[10.5px] text-[var(--text-muted)] leading-snug">
                    {{ assistant.modelsMessage }}
                  </div>
                </div>
              </template>

              <button
                type="button"
                class="inline-flex items-center gap-1 min-w-0 max-w-[138px] h-7 px-2 rounded-lg bg-[var(--bg-surface-sunken)] hover:bg-[var(--primary-color)]/10 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
                data-testid="model-switcher"
                :title="`当前模型：${assistant.activeModel || '系统默认'}`"
              >
                <SwapOutlined class="text-[10px] shrink-0" />
                <span class="truncate font-mono">{{ shortModelLabel }}</span>
              </button>
            </a-popover>
          </div>

          <!-- 右侧：停止 / 发送 -->
          <button
            v-if="assistant.busy"
            type="button"
            class="h-7 px-3 shrink-0 rounded-2xl border border-[var(--border-subtle)] text-[11px] font-semibold text-[var(--text-secondary)] hover:text-rose-500 hover:border-rose-500/30 hover:bg-rose-500/5 flex items-center gap-1 spring-transition cursor-pointer"
            data-testid="assistant-stop"
            @click="assistant.stopStream()"
          >
            <PauseOutlined />
            <span>停止</span>
          </button>

          <button
            v-else
            type="submit"
            class="h-7 px-3 shrink-0 rounded-2xl text-[11px] font-semibold flex items-center gap-1 spring-transition"
            :class="
              assistant.canAsk
                ? 'bg-[var(--primary-color)] text-white hover:opacity-90 active:scale-95 shadow-2xs cursor-pointer'
                : 'bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] opacity-70 cursor-not-allowed'
            "
            :disabled="!assistant.canAsk"
            data-testid="assistant-send"
          >
            <svg class="size-3 shrink-0" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path
                d="M14.5 1.5L7 9M14.5 1.5L10 14.5L7 9M14.5 1.5L1.5 6L7 9"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
            <span>发送</span>
          </button>
        </div>
      </div>
    </form>
  </div>
</template>
