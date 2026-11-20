<script setup lang="ts">
/**
 * 阅读页的 Aa 快捷排版面板。
 *
 * 只放「读的时候会临时改一下」的那几项：字号、行高、栏宽、段距、缩进、对齐。
 * 字体族、描边墨晕这类一次定好就不动的，留给设置页——面板一长就没人用它了。
 *
 * 直接写 settings store：store 里的 watch 是 flush:'sync' 的，拖动滑杆时
 * 正文立刻重排，所见即所得，不需要「应用」按钮。
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { BgColorsOutlined, FontSizeOutlined } from '@ant-design/icons-vue'
import { Slider as ASlider } from 'ant-design-vue'

import {
  READING_INDENT_MAX,
  useSettingsStore,
  type LetterSpacingOption,
  type TextAlignOption,
} from '@/stores/settings'

const settings = useSettingsStore()
const router = useRouter()

const letterSpacingOptions: { label: string; value: LetterSpacingOption; sample: string }[] = [
  { label: '紧凑', value: 'tight', sample: '-0.02em' },
  { label: '常规', value: 'normal', sample: '0' },
  { label: '舒适', value: 'wide', sample: '0.03em' },
  { label: '疏朗', value: 'wider', sample: '0.06em' },
]

const alignOptions: { label: string; value: TextAlignOption }[] = [
  { label: '左对齐', value: 'left' },
  { label: '两端对齐', value: 'justify' },
]

/** 字号只有 14~26 这一档，用加减按钮比滑杆精准，也不用瞄着轨道拖 */
const sizeLabel = computed(() => `${settings.fontSize}px`)

function stepSize(delta: number): void {
  const next = Math.max(14, Math.min(26, settings.fontSize + delta))
  settings.fontSize = next
}

/**
 * 让按钮在按住不放时连续加减。
 *
 * 单击一次只走一格，连着点十几下才能从 14 到 26 —— 按住 400ms 后进入
 * 每 90ms 一格，松手或移出立即停。
 */
let repeatTimer: number | null = null

function startRepeat(delta: number): void {
  stopRepeat()
  stepSize(delta)
  repeatTimer = window.setTimeout(() => {
    repeatTimer = window.setInterval(() => stepSize(delta), 90)
  }, 400)
}

function stopRepeat(): void {
  if (repeatTimer !== null) {
    window.clearTimeout(repeatTimer)
    window.clearInterval(repeatTimer)
    repeatTimer = null
  }
}

function openFullSettings(): void {
  void router.push({ name: 'settings', query: { tab: 'reading' } })
}
</script>

<template>
  <div class="w-[268px] select-none" data-testid="reader-style-panel">
    <!-- 字号：走加减，滑杆在这么窄的面板里不好按 -->
    <div class="flex items-center justify-between gap-2 mb-3">
      <span class="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-secondary)]">
        <FontSizeOutlined class="text-[var(--primary-color)]" />
        字号
      </span>
      <div class="flex items-center gap-1">
        <button
          type="button"
          class="grid size-6 place-items-center rounded-md border border-[var(--border-subtle)] text-xs font-bold text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/40 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
          :disabled="settings.fontSize <= 14"
          aria-label="缩小字号"
          data-testid="style-font-smaller"
          @pointerdown="startRepeat(-1)"
          @pointerup="stopRepeat"
          @pointerleave="stopRepeat"
          @pointercancel="stopRepeat"
        >
          A-
        </button>
        <span class="w-11 text-center font-mono text-[11px] font-bold text-[var(--primary-color)]" data-testid="style-font-size">
          {{ sizeLabel }}
        </span>
        <button
          type="button"
          class="grid size-6 place-items-center rounded-md border border-[var(--border-subtle)] text-xs font-bold text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/40 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
          :disabled="settings.fontSize >= 26"
          aria-label="放大字号"
          data-testid="style-font-larger"
          @pointerdown="startRepeat(1)"
          @pointerup="stopRepeat"
          @pointerleave="stopRepeat"
          @pointercancel="stopRepeat"
        >
          A+
        </button>
      </div>
    </div>

    <!-- 行高 -->
    <div class="mb-3" data-testid="style-line-height">
      <div class="flex items-center justify-between mb-1">
        <span class="text-[11px] font-medium text-[var(--text-secondary)]">行高</span>
        <span class="font-mono text-[10px] text-[var(--text-muted)]">{{ settings.lineHeight }}x</span>
      </div>
      <a-slider
        v-model:value="settings.lineHeight"
        :min="1.4"
        :max="2.4"
        :step="0.05"
        :tooltip="{ open: false }"
      />
    </div>

    <!-- 栏宽 -->
    <div class="mb-3" data-testid="style-measure">
      <div class="flex items-center justify-between mb-1">
        <span class="text-[11px] font-medium text-[var(--text-secondary)]">栏宽</span>
        <span class="font-mono text-[10px] text-[var(--text-muted)]">{{ settings.measure }}ch</span>
      </div>
      <a-slider
        v-model:value="settings.measure"
        :min="50"
        :max="90"
        :step="1"
        :tooltip="{ open: false }"
      />
    </div>

    <!-- 段距 -->
    <div class="mb-3" data-testid="style-paragraph-spacing">
      <div class="flex items-center justify-between mb-1">
        <span class="text-[11px] font-medium text-[var(--text-secondary)]">段间距</span>
        <span class="font-mono text-[10px] text-[var(--text-muted)]">{{ settings.paragraphSpacing }}em</span>
      </div>
      <a-slider
        v-model:value="settings.paragraphSpacing"
        :min="1.0"
        :max="2.4"
        :step="0.05"
        :tooltip="{ open: false }"
      />
    </div>

    <!-- 首行缩进 -->
    <div class="mb-3" data-testid="style-indent">
      <div class="flex items-center justify-between mb-1">
        <span class="text-[11px] font-medium text-[var(--text-secondary)]">首行缩进</span>
        <span class="font-mono text-[10px] text-[var(--text-muted)]">
          {{ settings.readingIndent > 0 ? `${settings.readingIndent}em` : '关闭' }}
        </span>
      </div>
      <a-slider
        v-model:value="settings.readingIndent"
        :min="0"
        :max="READING_INDENT_MAX"
        :step="0.5"
        :tooltip="{ open: false }"
      />
    </div>

    <!-- 字距 -->
    <div class="mb-3">
      <div class="text-[11px] font-medium text-[var(--text-secondary)] mb-1.5">字距</div>
      <div class="grid grid-cols-4 gap-1">
        <button
          v-for="opt in letterSpacingOptions"
          :key="opt.value"
          type="button"
          class="rounded-md py-1 text-[10px] font-medium cursor-pointer transition-colors"
          :class="
            settings.letterSpacing === opt.value
              ? 'bg-[var(--primary-color)] text-white font-semibold'
              : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          "
          :title="opt.sample"
          :data-testid="`style-letter-spacing-${opt.value}`"
          @click="settings.letterSpacing = opt.value"
        >
          {{ opt.label }}
        </button>
      </div>
    </div>

    <!-- 对齐 -->
    <div class="mb-2.5">
      <div class="text-[11px] font-medium text-[var(--text-secondary)] mb-1.5">对齐</div>
      <div class="grid grid-cols-2 gap-1">
        <button
          v-for="opt in alignOptions"
          :key="opt.value"
          type="button"
          class="rounded-md py-1 text-[10px] font-medium cursor-pointer transition-colors"
          :class="
            settings.readingAlign === opt.value
              ? 'bg-[var(--primary-color)] text-white font-semibold'
              : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          "
          :data-testid="`style-align-${opt.value}`"
          @click="settings.readingAlign = opt.value"
        >
          {{ opt.label }}
        </button>
      </div>
    </div>

    <button
      type="button"
      class="mt-1 flex w-full items-center justify-center gap-1.5 rounded-lg border border-[var(--border-subtle)] py-1.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--primary-color)] hover:border-[var(--primary-color)]/40 hover:bg-[var(--primary-color)]/5 cursor-pointer transition-colors"
      data-testid="style-open-settings"
      @click="openFullSettings"
    >
      <BgColorsOutlined />
      更多排版与字体渲染
    </button>
  </div>
</template>
