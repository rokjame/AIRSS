<script setup lang="ts">
/**
 * 原创手绘：现代极简阅读罗盘与知识聚流矢量图。
 * 用于欢迎页 / 占位工作台的中心装饰，完全淘汰硬编码渐变与 emoji 字符。
 * 纯几何矢量设计，层次分明，跟随当前主题主色及底色温润变化。
 */
defineProps<{
  size?: number | string
}>()
</script>

<template>
  <div class="relative flex items-center justify-center select-none">
    <svg
      :width="size || 160"
      :height="size || 160"
      viewBox="0 0 200 200"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      class="transition-transform duration-700 hover:rotate-6"
    >
      <defs>
        <!-- 放射光晕渐变 -->
        <radialGradient id="compass-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.18" />
          <stop offset="60%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.05" />
          <stop offset="100%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0" />
        </radialGradient>
        <!-- 主体线条渐变 -->
        <linearGradient id="compass-line-grad" x1="20" y1="20" x2="180" y2="180" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.9" />
          <stop offset="50%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.4" />
          <stop offset="100%" stop-color="var(--primary-color, #6366f1)" stop-opacity="0.8" />
        </linearGradient>
      </defs>

      <!-- 柔和弥散底层光晕 -->
      <circle cx="100" cy="100" r="90" fill="url(#compass-glow)" />

      <!-- 最外层极细同心虚线罗盘刻度环 -->
      <circle
        cx="100"
        cy="100"
        r="78"
        stroke="var(--primary-color, #6366f1)"
        stroke-opacity="0.25"
        stroke-width="1.2"
        stroke-dasharray="4 6"
      />

      <!-- 次外层平滑实体环 -->
      <circle
        cx="100"
        cy="100"
        r="64"
        stroke="var(--border-subtle, #cbd5e1)"
        stroke-width="1.5"
      />

      <!-- 八方天候刻度十字线 -->
      <line x1="100" y1="18" x2="100" y2="30" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" opacity="0.8" />
      <line x1="100" y1="170" x2="100" y2="182" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" opacity="0.8" />
      <line x1="18" y1="100" x2="30" y2="100" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" opacity="0.8" />
      <line x1="170" y1="100" x2="182" y2="100" stroke="var(--primary-color)" stroke-width="2" stroke-linecap="round" opacity="0.8" />

      <!-- 45度斜向微刻度节点 -->
      <circle cx="42" cy="42" r="2.5" fill="var(--primary-color)" opacity="0.5" />
      <circle cx="158" cy="42" r="2.5" fill="var(--primary-color)" opacity="0.5" />
      <circle cx="42" cy="158" r="2.5" fill="var(--primary-color)" opacity="0.5" />
      <circle cx="158" cy="158" r="2.5" fill="var(--primary-color)" opacity="0.5" />

      <!-- 中间内层轨道环 -->
      <circle
        cx="100"
        cy="100"
        r="46"
        stroke="url(#compass-line-grad)"
        stroke-width="1.8"
        stroke-dasharray="18 8"
      />

      <!-- 核心手绘图腾：立体三维展开书卷与知识引力流 -->
      <!-- 左侧书页翼 -->
      <path
        d="M100 125C84 116 66 117 56 122V78C66 73 84 72 100 81V125Z"
        fill="var(--bg-surface-raised, #ffffff)"
        stroke="var(--primary-color, #6366f1)"
        stroke-width="2"
        stroke-linejoin="round"
      />
      <!-- 右侧书页翼 -->
      <path
        d="M100 125C116 116 134 117 144 122V78C134 73 116 72 100 81V125Z"
        fill="var(--bg-surface-raised, #ffffff)"
        stroke="var(--primary-color, #6366f1)"
        stroke-width="2"
        stroke-linejoin="round"
      />
      <!-- 书页内部排版肌理线 -->
      <line x1="68" y1="91" x2="88" y2="94" stroke="var(--text-muted, #94a3b8)" stroke-width="1.2" stroke-linecap="round" opacity="0.6" />
      <line x1="68" y1="102" x2="88" y2="105" stroke="var(--text-muted, #94a3b8)" stroke-width="1.2" stroke-linecap="round" opacity="0.6" />
      <line x1="112" y1="94" x2="132" y2="91" stroke="var(--text-muted, #94a3b8)" stroke-width="1.2" stroke-linecap="round" opacity="0.6" />
      <line x1="112" y1="105" x2="132" y2="102" stroke="var(--text-muted, #94a3b8)" stroke-width="1.2" stroke-linecap="round" opacity="0.6" />

      <!-- 中轴书脊 -->
      <line x1="100" y1="81" x2="100" y2="125" stroke="var(--primary-color)" stroke-width="2.2" stroke-linecap="round" />

      <!-- 顶部悬浮的晶体星芒（纯几何手绘） -->
      <path
        d="M100 52L102.5 59.5L110 62L102.5 64.5L100 72L97.5 64.5L90 62L97.5 59.5L100 52Z"
        fill="var(--primary-color, #6366f1)"
      />
      <circle cx="100" cy="62" r="1.5" fill="white" />
    </svg>
  </div>
</template>
