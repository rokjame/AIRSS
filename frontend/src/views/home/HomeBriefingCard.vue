<script setup lang="ts">
/**
 * 每日智能简报概览卡片 (HomeBriefingCard)。
 * 核心原则：
 * 1. 严格使用真实的 AI 智能总结，杜绝简单截取 RSS 原始正文作为伪总结；
 * 2. 当 AI 服务暂不可用时，清晰明确地显示“AI 服务暂不可用”，引导配置，绝不强行展示原文；
 * 3. 来源标签自适应不折行、不挤压（whitespace-nowrap shrink-0），符合整体温润圆角主题。
 */
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  FileTextOutlined,
  CopyOutlined,
  CheckOutlined,
  DownOutlined,
  UpOutlined,
  ThunderboltOutlined,
  SettingOutlined,
} from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'

import type { EventGroup } from '@/api'
import AssistantSparkArt from '@/components/illustrations/AssistantSparkArt.vue'
import { convertText } from '@/utils/chinese'
import { useSettingsStore } from '@/stores/settings'

const props = defineProps<{
  dateLabel: string
  articleCount: number
  events: EventGroup[]
  aiSummaryText?: string | undefined
  isGenerating?: boolean | undefined
  assistantEnabled?: boolean | undefined
}>()

const emit = defineEmits<{
  (e: 'generateSummary'): void
  (e: 'selectArticle', articleId: number): void
}>()

const router = useRouter()
const settings = useSettingsStore()
const isExpanded = ref(true)
const copied = ref(false)

async function copyBriefing(): Promise<void> {
  if (!props.aiSummaryText) {
    message.info('当前尚无 AI 简报内容可复制')
    return
  }

  try {
    await navigator.clipboard.writeText(props.aiSummaryText)
    copied.value = true
    message.success('AI 简报内容已复制到剪贴板')
    setTimeout(() => {
      copied.value = false
    }, 2000)
  } catch {
    message.warning('复制失败，请手动选取复制')
  }
}
</script>

<template>
  <div
    class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-4 sm:p-5 shadow-xs hover:shadow-sm transition-all duration-300"
    data-testid="home-briefing-card"
  >
    <!-- 简报头部栏 -->
    <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-3">
      <div class="flex items-center gap-2.5 min-w-0">
        <div class="size-8 rounded-xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center shrink-0 border border-[var(--primary-color)]/20 shadow-xs">
          <AssistantSparkArt :size="18" />
        </div>
        <div class="min-w-0">
          <div class="flex items-center gap-2 flex-wrap">
            <h3 class="text-sm font-bold text-[var(--text-primary)] tracking-tight truncate leading-tight">
              {{ dateLabel }} · 智能速览简报
            </h3>
            <span
              v-if="aiSummaryText"
              class="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 font-semibold border border-emerald-500/20 shrink-0 whitespace-nowrap"
            >
              AI 总结已就绪
            </span>
            <span
              v-else-if="!assistantEnabled"
              class="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/10 text-amber-700 dark:text-amber-400 font-semibold border border-amber-500/20 shrink-0 whitespace-nowrap"
            >
              AI 网关未配置
            </span>
            <span
              v-else
              class="text-[10px] px-2 py-0.5 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold border border-[var(--primary-color)]/20 shrink-0 whitespace-nowrap"
            >
              待提炼
            </span>
          </div>
          <p class="text-[11px] text-[var(--text-muted)] mt-0.5 truncate">
            涵盖本日 <strong>{{ articleCount }}</strong> 篇资讯 · 归并 <strong>{{ events.length }}</strong> 组焦点热点
          </p>
        </div>
      </div>

      <!-- 右侧操作栏 -->
      <div class="flex items-center gap-2 self-start sm:self-auto shrink-0">
        <!-- 复制简报按钮（仅当有 AI 文本时可见） -->
        <button
          v-if="aiSummaryText"
          type="button"
          class="flex items-center gap-1.5 h-7 px-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] hover:bg-[var(--bg-surface-raised)] text-[11px] font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-all cursor-pointer whitespace-nowrap shadow-2xs"
          title="复制 AI 简报内容"
          @click="copyBriefing"
        >
          <component :is="copied ? CheckOutlined : CopyOutlined" class="text-xs" :class="{ 'text-emerald-500': copied }" />
          <span>{{ copied ? '已复制' : '复制简报' }}</span>
        </button>

        <!-- 一键 AI 提炼按钮 -->
        <button
          type="button"
          class="flex items-center gap-1.5 h-7 px-3 rounded-xl bg-[var(--primary-color)] text-[11px] font-semibold text-white shadow-xs hover:opacity-90 active:scale-95 transition-all cursor-pointer whitespace-nowrap"
          :disabled="isGenerating || !assistantEnabled"
          @click="emit('generateSummary')"
        >
          <ThunderboltOutlined :class="{ 'animate-spin': isGenerating }" class="text-xs" />
          <span>{{ isGenerating ? 'AI 归纳中…' : aiSummaryText ? '重新生成' : 'AI 深度提炼' }}</span>
        </button>

        <!-- 折叠/展开按钮 -->
        <button
          type="button"
          class="grid size-7 place-items-center rounded-xl text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-sunken)] transition-colors cursor-pointer"
          :title="isExpanded ? '收起简报' : '展开简报'"
          @click="isExpanded = !isExpanded"
        >
          <component :is="isExpanded ? UpOutlined : DownOutlined" class="text-xs" />
        </button>
      </div>
    </div>

    <!-- 简报内容区（可折叠） -->
    <div v-if="isExpanded" class="mt-3.5 space-y-3">
      <!-- 状态一：正在生成中 -->
      <div
        v-if="isGenerating"
        class="flex flex-col items-center justify-center p-6 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] text-center space-y-2.5"
      >
        <AssistantSparkArt :size="32" class="animate-bounce" />
        <p class="text-xs font-bold text-[var(--text-primary)]">
          AI 正在对本日 {{ articleCount }} 篇资讯与多源热点进行全盘归纳提炼…
        </p>
        <p class="text-[11px] text-[var(--text-muted)] max-w-md">
          系统正在调用 Map-Reduce 批量分析引擎，进行语义聚类、去重与重点事件归纳，生成后将在此完整呈现。
        </p>
      </div>

      <!-- 状态二：AI 总结已就绪，完整呈现结构化简报 -->
      <div
        v-else-if="aiSummaryText"
        class="rounded-xl bg-[var(--bg-surface-sunken)] p-4 text-xs leading-relaxed text-[var(--text-primary)] border border-[var(--border-subtle)] space-y-2 whitespace-pre-wrap break-words"
      >
        <div class="flex items-center gap-1.5 text-[11px] font-bold text-[var(--primary-color)] pb-1 border-b border-[var(--border-subtle)]/60">
          <FileTextOutlined />
          <span>今日全局 AI 深度总结速报</span>
        </div>
        <div>{{ aiSummaryText }}</div>
      </div>

      <!-- 状态三：AI 暂不可用（未配置网关）——坚决不硬塞原文！直接清晰提示 -->
      <div
        v-else-if="!assistantEnabled"
        class="flex flex-col sm:flex-row items-center justify-between gap-3 p-4 rounded-xl bg-[var(--bg-surface-sunken)] border border-dashed border-[var(--border-subtle)] text-xs text-[var(--text-secondary)]"
      >
        <div class="flex items-center gap-3">
          <div class="size-8 rounded-xl bg-amber-500/10 text-amber-600 dark:text-amber-400 flex items-center justify-center shrink-0 text-sm">
            <SettingOutlined />
          </div>
          <div>
            <p class="font-bold text-[var(--text-primary)] text-xs">AI 简报服务暂不可用</p>
            <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
              本实例尚未配置 AI 服务网关，暂无法生成今日智能速览简报。接入大模型后即可启用全篇批量速览；基础 RSS 阅读不受影响。
            </p>
          </div>
        </div>

        <button
          type="button"
          class="flex items-center gap-1.5 h-7 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[11px] font-semibold text-[var(--primary-color)] hover:bg-[var(--primary-color)]/5 transition-all cursor-pointer shrink-0 whitespace-nowrap shadow-2xs"
          @click="router.push({ path: '/settings', query: { tab: 'ai-config' } })"
        >
          <SettingOutlined class="text-xs" />
          <span>前往配置网关 →</span>
        </button>
      </div>

      <!-- 状态四：AI 已就绪但尚未生成 -->
      <div
        v-else
        class="flex flex-col sm:flex-row items-center justify-between gap-3 p-4 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)] text-xs"
      >
        <div class="flex items-center gap-3">
          <AssistantSparkArt :size="24" class="shrink-0" />
          <div>
            <p class="font-bold text-[var(--text-primary)] text-xs">今日 AI 深度简报尚未生成</p>
            <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
              本日已聚合 {{ articleCount }} 篇资讯与 {{ events.length }} 组热点。点击右侧按钮，AI 将全面分析当天所有资讯，自动提炼大盘脉络与要闻速览。
            </p>
          </div>
        </div>

        <button
          type="button"
          class="flex items-center gap-1.5 h-7 px-3 rounded-xl bg-[var(--primary-color)] text-[11px] font-semibold text-white shadow-xs hover:opacity-90 active:scale-95 transition-all cursor-pointer shrink-0 whitespace-nowrap"
          @click="emit('generateSummary')"
        >
          <ThunderboltOutlined class="text-xs" />
          <span>立即生成今日简报</span>
        </button>
      </div>

      <!-- 跨源热点微标签列表（若存在多源事件，提供来源胶囊指示，决不挤压折行） -->
      <div v-if="events.length > 0" class="pt-2 border-t border-[var(--border-subtle)]/60 flex flex-wrap items-center gap-2 text-xs">
        <span class="text-[11px] text-[var(--text-muted)] shrink-0 font-medium whitespace-nowrap">
          已归并热点:
        </span>
        <button
          v-for="ev in events"
          :key="ev.articles[0]?.article_id"
          type="button"
          class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[color-mix(in_srgb,var(--primary-color)_8%,var(--bg-surface-sunken))] border border-[var(--border-subtle)] text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/30 transition-all cursor-pointer shrink-0 whitespace-nowrap"
          @click="ev.articles[0] && emit('selectArticle', ev.articles[0].article_id)"
        >
          <span class="size-1.5 rounded-full bg-[var(--primary-color)] shrink-0" />
          <span class="truncate max-w-[200px]">{{ convertText(ev.articles[0]?.title || '', settings.chineseVariant) }}</span>
          <span class="text-[10px] opacity-60">({{ ev.articles.length }}源)</span>
        </button>
      </div>
    </div>
  </div>
</template>
