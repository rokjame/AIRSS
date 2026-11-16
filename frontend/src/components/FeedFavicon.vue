<script setup lang="ts">
/**
 * 订阅源 Favicon 图标组件。
 * 优先展示订阅源真实 favicon / logo 图片（防盗链 no-referrer），
 * 加载失败或无图片时自动回退为主题自适应的 RSS 矢量广播徽标。
 */
import { ref, watch } from 'vue'

const props = defineProps<{
  imageUrl?: string | null | undefined
  title?: string | null | undefined
  size?: number | undefined
}>()

const imageFailed = ref(false)

watch(
  () => props.imageUrl,
  () => {
    imageFailed.value = false
  },
)
</script>

<template>
  <span
    class="shrink-0 inline-flex items-center justify-center select-none rounded-xs overflow-hidden"
    :style="{ width: `${size || 14}px`, height: `${size || 14}px` }"
  >
    <img
      v-if="imageUrl && !imageFailed"
      :src="imageUrl"
      :alt="title || 'feed'"
      loading="lazy"
      referrerpolicy="no-referrer"
      class="w-full h-full object-contain rounded-xs"
      @error="imageFailed = true"
    />
    <svg
      v-else
      class="w-full h-full text-[var(--primary-color)]/75 group-hover:text-[var(--primary-color)] transition-colors"
      viewBox="0 0 16 16"
      fill="currentColor"
      xmlns="http://www.w3.org/2000/svg"
    >
      <circle cx="3.5" cy="12.5" r="1.6" />
      <path d="M2.5 7.5a6 6 0 0 1 6 6H7a4.5 4.5 0 0 0-4.5-4.5V7.5z" />
      <path d="M2.5 3.5a10 10 0 0 1 10 10H11A8.5 8.5 0 0 0 2.5 5V3.5z" />
    </svg>
  </span>
</template>
