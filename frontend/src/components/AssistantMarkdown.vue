<script setup lang="ts">
import { computed } from 'vue'
import { message } from 'ant-design-vue'

import { renderMarkdown } from '@/utils/markdown'

const props = withDefaults(
  defineProps<{
    content: string
    streaming?: boolean
    citedIndices?: number[]
  }>(),
  {
    streaming: false,
    citedIndices: () => [],
  },
)

const emit = defineEmits<{
  cite: [index: number]
}>()

const renderedHtml = computed(() => {
  const indexSet = new Set(props.citedIndices)
  return renderMarkdown(props.content, indexSet)
})

function handleClick(event: MouseEvent): void {
  const target = event.target as HTMLElement | null
  if (!target) return

  const citeBtn = target.closest<HTMLElement>('[data-cite-index]')
  if (citeBtn) {
    const idx = Number(citeBtn.dataset.citeIndex)
    if (Number.isFinite(idx) && idx > 0) emit('cite', idx)
    return
  }

  const copyBtn = target.closest<HTMLElement>('[data-copy-code]')
  if (copyBtn) {
    const codeEl = copyBtn.closest('.md-code-block')?.querySelector('pre code')
    const text = codeEl?.textContent ?? ''
    if (!text) return
    void navigator.clipboard?.writeText(text).then(() => {
      message.success('代码已复制')
    })
  }
}
</script>

<template>
  <div class="md-prose-wrap">
    <!-- eslint-disable-next-line vue/no-v-html -->
    <div class="md-prose" v-html="renderedHtml" @click="handleClick" />
    <span v-if="streaming" class="md-stream-cursor" aria-hidden="true" />
  </div>
</template>
