<script setup lang="ts">
/**
 * 原创手绘：显示模式三大主题卡片矢量插图。
 * 彻底替换 emoji（☀️ 🌙 💻），采用高水准几何矢量手绘。
 */
defineProps<{
  mode: 'light' | 'dark' | 'system'
  active?: boolean
}>()
</script>

<template>
  <div class="relative size-10 flex items-center justify-center select-none transition-transform duration-300 group-hover:scale-110">
    <!-- 1. 浅色模式：晨曦朝阳与光芒破晓 -->
    <svg
      v-if="mode === 'light'"
      width="36"
      height="36"
      viewBox="0 0 36 36"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <circle cx="18" cy="18" r="7" fill="var(--primary-color)" />
      <!-- 光晕环 -->
      <circle cx="18" cy="18" r="10" stroke="var(--primary-color)" stroke-opacity="0.3" stroke-width="1.2" stroke-dasharray="3 3" />
      <!-- 8 方向八面体朝阳芒针 -->
      <line x1="18" y1="3" x2="18" y2="6.5" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" />
      <line x1="18" y1="29.5" x2="18" y2="33" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" />
      <line x1="3" y1="18" x2="6.5" y2="18" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" />
      <line x1="29.5" y1="18" x2="33" y2="18" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" />
      <!-- 45度斜向光芒 -->
      <line x1="7.5" y1="7.5" x2="10" y2="10" stroke="var(--primary-color)" stroke-width="1.6" stroke-linecap="round" opacity="0.8" />
      <line x1="26" y1="26" x2="28.5" y2="28.5" stroke="var(--primary-color)" stroke-width="1.6" stroke-linecap="round" opacity="0.8" />
      <line x1="28.5" y1="7.5" x2="26" y2="10" stroke="var(--primary-color)" stroke-width="1.6" stroke-linecap="round" opacity="0.8" />
      <line x1="10" y1="26" x2="7.5" y2="28.5" stroke="var(--primary-color)" stroke-width="1.6" stroke-linecap="round" opacity="0.8" />
      <circle cx="18" cy="18" r="3.5" fill="white" fill-opacity="0.9" />
    </svg>

    <!-- 2. 深色模式：暗夜弧月与双环星轨 -->
    <svg
      v-else-if="mode === 'dark'"
      width="36"
      height="36"
      viewBox="0 0 36 36"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <!-- 背景星芒引力环 -->
      <ellipse cx="18" cy="18" rx="14" ry="5.5" transform="rotate(-28 18 18)" stroke="var(--primary-color)" stroke-opacity="0.35" stroke-width="1.2" stroke-dasharray="3 4" />
      <!-- 纯手绘优雅新月弯弧 -->
      <path
        d="M23 9C16.37 9 11 14.37 11 21C11 24.36 12.38 27.4 14.62 29.58C13.62 29.85 12.58 30 11.5 30C5.15 30 0 24.85 0 18.5C0 12.15 5.15 7 11.5 7C16.14 7 20.12 9.77 21.91 13.75C22.26 12.22 22.63 10.63 23 9Z"
        transform="translate(4, -2)"
        fill="var(--primary-color)"
      />
      <!-- 小伴星（手绘四角星芒） -->
      <path d="M26 8L27 11L30 12L27 13L26 16L25 13L22 12L25 11L26 8Z" fill="var(--primary-color)" opacity="0.9" />
      <circle cx="10" cy="11" r="1.2" fill="var(--primary-color)" opacity="0.6" />
      <circle cx="27" cy="24" r="1.4" fill="var(--primary-color)" opacity="0.75" />
    </svg>

    <!-- 3. 跟随系统模式：自适应双层视窗与环境感应芯片 -->
    <svg
      v-else
      width="36"
      height="36"
      viewBox="0 0 36 36"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <!-- 底层视窗（象征自适应底层系统） -->
      <rect x="7" y="5" width="22" height="16" rx="3.5" stroke="var(--text-muted)" stroke-width="1.3" fill="var(--bg-surface-sunken)" opacity="0.7" />
      <!-- 前层活动视窗（象征智能自适应） -->
      <rect x="11" y="11" width="21" height="17" rx="3.5" fill="var(--bg-surface-raised)" stroke="var(--primary-color)" stroke-width="1.6" />
      <!-- 视窗标题栏与三个微圆点 -->
      <line x1="11" y1="16" x2="32" y2="16" stroke="var(--border-subtle)" stroke-width="1" />
      <circle cx="14" cy="13.5" r="1" fill="var(--primary-color)" />
      <circle cx="17" cy="13.5" r="1" fill="var(--primary-color)" opacity="0.6" />
      <circle cx="20" cy="13.5" r="1" fill="var(--primary-color)" opacity="0.3" />
      <!-- 视窗内容代码排版线 -->
      <line x1="14.5" y1="20" x2="23" y2="20" stroke="var(--primary-color)" stroke-width="1.5" stroke-linecap="round" />
      <line x1="14.5" y1="23.5" x2="28" y2="23.5" stroke="var(--text-muted)" stroke-width="1.2" stroke-linecap="round" opacity="0.6" />
      <!-- 智能感应旋转微光点 -->
      <circle cx="6" cy="27" r="2" fill="var(--primary-color)" />
    </svg>
  </div>
</template>
