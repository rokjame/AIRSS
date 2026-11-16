<script setup lang="ts">
/**
 * 原创手绘 AIRSS 专属品牌矢量徽标：
 * 将开放声波 (RSS Broadcast Wave) 与翻开的智慧书页 (Open Codex) 融合，
 * 纯矢量绘制，完全跟随主题主色 var(--primary-color)。
 */
defineProps<{
  size?: number | string
}>()
</script>

<template>
  <svg
    :width="size || 24"
    :height="size || 24"
    viewBox="0 0 32 32"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    class="shrink-0 transition-transform duration-300 group-hover:scale-105"
  >
    <defs>
      <linearGradient id="airss-logo-grad" x1="4" y1="4" x2="28" y2="28" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="var(--primary-color, #6366f1)" />
        <stop offset="100%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.8" />
      </linearGradient>
    </defs>
    <!-- 背景圆角底座 -->
    <rect width="32" height="32" rx="9" fill="url(#airss-logo-grad)" />
    
    <!-- 内部手绘几何图腾：翻开的书页与知识天线 -->
    <!-- 左半书页 -->
    <path
      d="M16 23C13.5 21.8 9.5 21.8 7 23V11C9.5 9.8 13.5 9.8 16 11V23Z"
      fill="white"
      fill-opacity="0.9"
    />
    <!-- 右半书页 -->
    <path
      d="M16 23C18.5 21.8 22.5 21.8 25 23V11C22.5 9.8 18.5 9.8 16 11V23Z"
      fill="white"
      fill-opacity="0.95"
    />
    <!-- 书脊中轴线 -->
    <line x1="16" y1="10" x2="16" y2="23" stroke="currentColor" stroke-opacity="0.25" stroke-width="1.2" stroke-linecap="round" />
    
    <!-- 顶部手绘 RSS 智慧声波辐射弧 -->
    <path
      d="M10 7.5C13.5 5.5 18.5 5.5 22 7.5"
      stroke="white"
      stroke-width="1.6"
      stroke-linecap="round"
      fill="none"
      opacity="0.9"
    />
    <path
      d="M12.5 9C14.5 7.8 17.5 7.8 19.5 9"
      stroke="white"
      stroke-width="1.4"
      stroke-linecap="round"
      fill="none"
      opacity="0.75"
    />
    <!-- 核心能量光点 -->
    <circle cx="16" cy="11.5" r="1.2" fill="white" />
  </svg>
</template>
