<script setup lang="ts">
/**
 * 原创手绘：AI 伴读思维火花与灵感脉冲矢量组件。
 * 专用于 AI 助手面板顶栏、空状态及快捷推荐引导，彻底淘汰通用灯泡与 emoji 字符。
 * 纯矢量数学几何绘制，严格跟随当前主题主色 var(--primary-color)。
 */
defineProps<{
  size?: number | string
  variant?: 'empty' | 'badge' | 'spark'
}>()
</script>

<template>
  <div class="relative inline-flex items-center justify-center select-none">
    <svg
      :width="size || 44"
      :height="size || 44"
      viewBox="0 0 48 48"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      class="transition-transform duration-500 hover:scale-105"
    >
      <defs>
        <radialGradient id="spark-halo" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.25" />
          <stop offset="70%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.06" />
          <stop offset="100%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0" />
        </radialGradient>

        <linearGradient id="spark-core-grad" x1="12" y1="8" x2="36" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="var(--primary-color, #6366f1)" stop-opacity="1" />
          <stop offset="50%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.75" />
          <stop offset="100%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.9" />
        </linearGradient>
      </defs>

      <!-- 弥散背景柔光 -->
      <circle cx="24" cy="24" r="22" fill="url(#spark-halo)" />

      <!-- 外层思维共振虚线环 -->
      <circle
        cx="24"
        cy="24"
        r="18"
        stroke="var(--primary-color, #6366f1)"
        stroke-opacity="0.25"
        stroke-width="1.2"
        stroke-dasharray="2 3"
      />

      <!-- 四向极光菱形射线（核心火花） -->
      <path
        d="M24 10C24 17 21 21 14 24C21 27 24 31 24 38C24 31 27 27 34 24C27 21 24 17 24 10Z"
        fill="url(#spark-core-grad)"
      />

      <!-- 次级伴生微光星点 -->
      <circle cx="34" cy="14" r="1.8" fill="var(--primary-color, #6366f1)" fill-opacity="0.7" />
      <circle cx="14" cy="34" r="1.4" fill="var(--primary-color, #6366f1)" fill-opacity="0.5" />
      <circle cx="13" cy="15" r="1.2" fill="var(--primary-color, #6366f1)" fill-opacity="0.4" />
      <circle cx="35" cy="33" r="1.2" fill="var(--primary-color, #6366f1)" fill-opacity="0.4" />

      <!-- 中心致密知识能量微核 -->
      <circle cx="24" cy="24" r="2.5" fill="#ffffff" fill-opacity="0.95" />
    </svg>
  </div>
</template>
