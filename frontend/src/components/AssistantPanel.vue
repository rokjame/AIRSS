<script setup lang="ts">
/**
 * 现代亚克力 AI 智能助手面板。
 *
 * 支持三类语义上下文（当前文章 / 知识库 / 批量分析），提供流式交互、
 * 答案引用溯源高亮与一键提问快捷芯片。
 */
import { computed, nextTick, ref, watch } from 'vue'
import { Tooltip as ATooltip } from 'ant-design-vue'
import {
  PauseOutlined,
  RightOutlined,
  ClearOutlined,
  BookOutlined,
} from '@ant-design/icons-vue'

import AssistantSparkArt from '@/components/illustrations/AssistantSparkArt.vue'
import { useAssistantStore, type AssistantContext } from '@/stores/assistant'
import { useFeedStore } from '@/stores/feed'
import { useUiStore } from '@/stores/ui'

const assistant = useAssistantStore()
const feeds = useFeedStore()
const ui = useUiStore()

const contexts: { key: AssistantContext; label: string }[] = [
  { key: 'article', label: '当前文章' },
  { key: 'kb', label: '知识库' },
  { key: 'batch', label: '批量分析' },
]

const quickPrompts = [
  '总结本文核心论点与结论',
  '提取关键数据与事实支撑',
  '针对文章主题列出行动建议',
]

const scroller = ref<HTMLElement | null>(null)

const openTitle = computed(() => {
  if (assistant.articleId == null) return ''
  return feeds.articles.find((item) => item.id === assistant.articleId)?.title ?? ''
})

async function submit(): Promise<void> {
  await assistant.ask()
  queueMicrotask(() => {
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
  })
}

function sendQuickPrompt(prompt: string): void {
  assistant.question = prompt
  void submit()
}

watch(
  () => assistant.turns.length,
  async () => {
    await nextTick()
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
  },
)
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)]" data-testid="assistant">
    <!-- 头部栏 -->
    <div class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-4 glass-header">
      <div class="flex items-center gap-2.5 min-w-0">
        <div class="size-7 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] border border-[var(--primary-color)]/20 flex items-center justify-center shrink-0 shadow-2xs">
          <AssistantSparkArt :size="16" />
        </div>
        <div class="flex items-center gap-1.5 min-w-0">
          <span class="text-xs font-bold text-[var(--text-primary)]">AI 助手</span>
          <span class="truncate text-[10px] px-1.5 py-0.5 rounded-full bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)]">
            {{ assistant.contextLabel }}
          </span>
        </div>
      </div>

      <div class="flex items-center gap-1">
        <a-tooltip v-if="assistant.turns.length > 0" title="清空对话历史">
          <button
            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-rose-500 hover:bg-[var(--bg-surface-raised)] transition-colors cursor-pointer"
            aria-label="清空对话历史"
            @click="assistant.reset()"
          >
            <ClearOutlined />
          </button>
        </a-tooltip>
        <a-tooltip title="收起助手">
          <button
            class="grid size-7 place-items-center rounded-lg text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-raised)] transition-colors cursor-pointer"
            aria-label="收起助手"
            @click="ui.toggleRight()"
          >
            <RightOutlined />
          </button>
        </a-tooltip>
      </div>
    </div>

    <!-- 上下文切换器：与全站筛选数据栏完全同构的高级胶囊分段控制器 -->
    <div class="px-3 py-2 bg-[var(--bg-surface)] border-b border-[var(--border-subtle)] shrink-0">
      <div class="grid grid-cols-3 gap-1 p-0.5 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] text-xs">
        <button
          v-for="item in contexts"
          :key="item.key"
          type="button"
          class="px-2 py-1.5 rounded-lg font-semibold spring-transition cursor-pointer text-xs text-center truncate"
          :class="
            assistant.context === item.key
              ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          "
          :data-testid="`context-${item.key}`"
          @click="assistant.setContext(item.key)"
        >
          {{ item.label }}
        </button>
      </div>
    </div>

    <!-- 当前绑定文章指示 -->
    <a-tooltip v-if="assistant.context === 'article'" :title="openTitle || '尚未打开任何文章'">
      <div
        class="mx-3 mt-2.5 flex items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3 py-1.5 text-[11px] text-[var(--text-secondary)]"
      >
        <BookOutlined class="text-[var(--primary-color)] shrink-0 text-xs" />
        <span class="truncate font-medium">{{ openTitle || '尚未打开任何文章' }}</span>
      </div>
    </a-tooltip>

    <!-- 消息对话流 -->
    <div ref="scroller" class="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
      <!-- 未配置 AI 提示 -->
      <div
        v-if="!assistant.enabled"
        class="rounded-2xl border border-dashed border-[var(--border-subtle)] p-5 text-xs text-[var(--text-muted)] bg-[var(--bg-surface-raised)] text-center shadow-xs"
      >
        <div class="mx-auto mb-2.5 flex items-center justify-center">
          <AssistantSparkArt :size="48" />
        </div>
        <p class="font-bold text-[var(--text-primary)]">还没有配置 AI 服务</p>
        <p class="mt-1 text-[11px] text-[var(--text-muted)]">基础 RSS 订阅阅读不受影响，随时可在设置中接入</p>
      </div>

      <!-- 快捷提问气泡 -->
      <div v-if="assistant.turns.length === 0 && assistant.enabled" class="py-2 space-y-2.5">
        <div class="flex items-center gap-1.5 text-xs font-bold text-[var(--text-primary)]">
          <AssistantSparkArt :size="16" />
          <span>推荐提问</span>
        </div>
        <button
          v-for="prompt in quickPrompts"
          :key="prompt"
          class="w-full text-left p-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] hover:border-[var(--primary-color)]/40 hover:shadow-xs text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] spring-transition cursor-pointer"
          @click="sendQuickPrompt(prompt)"
        >
          {{ prompt }}
        </button>
      </div>

      <!-- 消息轮次 -->
      <div v-for="(turn, index) in assistant.turns" :key="index" class="space-y-1 text-xs">
        <div class="flex items-center gap-2 px-1">
          <span class="font-semibold text-[10px] text-[var(--text-muted)]">
            {{ turn.role === 'user' ? '你' : 'AIRSS Copilot' }}
          </span>
        </div>

        <div
          class="rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed spring-transition"
          :class="
            turn.role === 'user'
              ? 'bg-[var(--primary-color)] text-white ml-6 rounded-tr-sm shadow-xs'
              : 'bg-[var(--bg-surface-raised)] text-[var(--text-primary)] border border-[var(--border-subtle)] mr-4 rounded-tl-sm shadow-xs'
          "
        >
          <div class="whitespace-pre-wrap break-words">
            {{ turn.content }}<span v-if="turn.streaming" class="ds-loading text-[var(--text-muted)]"> ·</span>
          </div>

          <!-- 溯源引用标签 -->
          <div v-if="turn.citations.length > 0" class="mt-2.5 pt-2 border-t border-[var(--border-subtle)] flex flex-wrap gap-1.5">
            <button
              v-for="cite in turn.citations"
              :key="cite.index"
              class="inline-flex items-center gap-1 rounded-full bg-[var(--primary-color)]/10 px-2.5 py-0.5 text-[10px] font-semibold text-[var(--primary-color)] hover:bg-[var(--primary-color)]/20 transition-colors border border-[var(--primary-color)]/20"
              data-testid="citation"
              @click="assistant.followCitation(cite)"
            >
              <span>📌 {{ cite.label }}</span>
            </button>
          </div>
        </div>
      </div>

      <div v-if="assistant.error" class="text-xs text-rose-500 p-3 bg-rose-500/10 rounded-xl border border-rose-500/20">
        {{ assistant.error }}
      </div>
    </div>

    <!-- 底部提问输入栏 -->
    <form class="shrink-0 border-t border-[var(--border-subtle)] p-3 bg-[var(--bg-surface-raised)]" @submit.prevent="submit">
      <div class="flex items-end gap-2">
        <textarea
          v-model="assistant.question"
          rows="2"
          class="min-h-[44px] max-h-32 flex-1 resize-none rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-4 py-2.5 text-xs text-[var(--text-primary)] outline-none focus:outline-none focus:border-[var(--primary-color)] focus:ring-2 focus:ring-[var(--primary-color)]/20 focus:bg-[var(--bg-surface-raised)] transition-all duration-200 placeholder:text-[var(--text-muted)]"
          placeholder="问问 AI 伴读助手…"
          data-testid="assistant-input"
          @keydown.enter.exact.prevent="submit"
        />

        <button
          v-if="assistant.busy"
          type="button"
          class="h-[44px] px-3.5 shrink-0 rounded-2xl border border-[var(--border-subtle)] text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface-raised)] flex items-center gap-1 spring-transition cursor-pointer"
          data-testid="assistant-stop"
          @click="assistant.stopStream()"
        >
          <PauseOutlined />
          <span>停止</span>
        </button>

        <button
          v-else
          type="submit"
          class="h-[44px] px-4 shrink-0 rounded-2xl text-xs font-semibold flex items-center gap-1.5 spring-transition shadow-2xs"
          :class="
            assistant.canAsk
              ? 'bg-[var(--primary-color)] text-white hover:opacity-90 active:scale-95 shadow-xs cursor-pointer'
              : 'bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)] opacity-70 cursor-not-allowed'
          "
          :disabled="!assistant.canAsk"
          data-testid="assistant-send"
        >
          <svg class="size-3.5 shrink-0" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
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
    </form>
  </div>
</template>
