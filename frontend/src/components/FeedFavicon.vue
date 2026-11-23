<script setup lang="ts">
/**
 * 订阅源 Favicon 图标组件。
 * 优先展示订阅源真实 favicon / logo 图片（防盗链 no-referrer），
 * 加载失败或无图片时自动回退为主题自适应的 RSS 矢量徽标。
 *
 * 两处都不能省：
 * - 回退徽标始终垫在下面，图片只是盖在上面的一层。图片请求慢或挂着不返回时，
 *   槽位里也有东西，不会出现一个洞。
 * - 图片失败后按间隔重试几次，并监听 online 事件在网络回来时重来。开机时网络
 *   还没起来、CDN 抖一下，都会让请求失败；之前一次失败就永久回退，得整页刷新
 *   才恢复，用户看到的就是「图标全都不见了」。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{
  imageUrl?: string | null | undefined
  title?: string | null | undefined
  size?: number | undefined
}>()

/** 第 n 次失败后等多久再试；用尽后放弃，只留回退徽标。 */
const RETRY_DELAYS_MS = [800, 2400, 6000]

const failedAttempts = ref(0)
const imageFailed = ref(false)
const imageLoaded = ref(false)
/** 每次重试换一个新的 img 元素，浏览器才会真正重新发起请求。 */
const imageKey = ref(0)

let timer: ReturnType<typeof setTimeout> | undefined

function stopTimer(): void {
  if (timer !== undefined) {
    clearTimeout(timer)
    timer = undefined
  }
}

function reset(): void {
  stopTimer()
  failedAttempts.value = 0
  imageFailed.value = false
  imageLoaded.value = false
  imageKey.value += 1
}

function handleLoad(): void {
  imageLoaded.value = true
}

function handleError(): void {
  imageLoaded.value = false
  const delay = RETRY_DELAYS_MS[failedAttempts.value]
  failedAttempts.value += 1
  if (delay === undefined) {
    imageFailed.value = true
    return
  }
  stopTimer()
  timer = setTimeout(() => {
    timer = undefined
    imageKey.value += 1
  }, delay)
}

function handleOnline(): void {
  if (imageFailed.value || !imageLoaded.value) {
    reset()
  }
}

watch(() => props.imageUrl, reset)

onMounted(() => window.addEventListener('online', handleOnline))
onBeforeUnmount(() => {
  stopTimer()
  window.removeEventListener('online', handleOnline)
})
</script>

<template>
  <span
    class="relative shrink-0 inline-flex items-center justify-center select-none rounded-xs overflow-hidden"
    :style="{ width: `${size || 14}px`, height: `${size || 14}px` }"
  >
    <!-- 垫底的回退徽标：图片没到之前先让人看见有个源，而不是一个空格 -->
    <svg
      class="absolute inset-0 h-full w-full text-[var(--primary-color)]/75 group-hover:text-[var(--primary-color)] transition-colors"
      viewBox="0 0 16 16"
      fill="currentColor"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
    >
      <circle cx="3.5" cy="12.5" r="1.6" />
      <path d="M2.5 7.5a6 6 0 0 1 6 6H7a4.5 4.5 0 0 0-4.5-4.5V7.5z" />
      <path d="M2.5 3.5a10 10 0 0 1 10 10H11A8.5 8.5 0 0 0 2.5 5V3.5z" />
    </svg>

    <img
      v-if="imageUrl && !imageFailed"
      :key="imageKey"
      :src="imageUrl"
      :alt="title || 'feed'"
      loading="lazy"
      decoding="async"
      referrerpolicy="no-referrer"
      class="relative h-full w-full object-contain rounded-xs transition-opacity duration-200"
      :class="imageLoaded ? 'opacity-100' : 'opacity-0'"
      @load="handleLoad"
      @error="handleError"
    />
  </span>
</template>
