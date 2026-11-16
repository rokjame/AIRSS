<script setup lang="ts">
import { computed } from 'vue'
import {
  Drawer as ADrawer,
  Switch as ASwitch,
  Slider as ASlider,
  Button as AButton,
} from 'ant-design-vue'
import {
  CheckOutlined,
  BgColorsOutlined,
  ThunderboltOutlined,
  AppstoreOutlined,
} from '@ant-design/icons-vue'
import { useThemeStore, type GlassIntensity } from '@/stores/theme'

const themeStore = useThemeStore()

const glassOptions: { label: string; value: GlassIntensity; desc: string }[] = [
  { label: '关闭', value: 'none', desc: '0px · 纯色不透明' },
  { label: '柔和', value: 'soft', desc: '8px · 细腻磨砂' },
  { label: '平衡', value: 'balanced', desc: '16px · 经典亚克力' },
  { label: '增强', value: 'deep', desc: '24px · 高景深玻璃' },
]

const currentGlassIndex = computed({
  get: () => {
    const map: Record<GlassIntensity, number> = { none: 0, soft: 1, balanced: 2, deep: 3 }
    return map[themeStore.glassIntensity] ?? 2
  },
  set: (idx: number) => {
    const list: GlassIntensity[] = ['none', 'soft', 'balanced', 'deep']
    themeStore.setGlassIntensity(list[idx] || 'balanced')
  },
})
</script>

<template>
  <a-drawer
    v-model:open="themeStore.drawerVisible"
    title="视觉与个性化风格"
    placement="right"
    :width="380"
    :body-style="{ padding: '20px 24px' }"
    class="theme-drawer-custom"
  >
    <div class="space-y-6">
      <!-- 0. 主题风格套系预设 -->
      <section>
        <div class="flex items-center gap-2 mb-2.5">
          <AppstoreOutlined class="text-[var(--primary-color)] text-sm" />
          <span class="text-sm font-semibold text-[var(--text-primary)]">主题风格套系</span>
          <span class="text-xs text-[var(--text-muted)]">新中式·极地·墨金</span>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <button
            v-for="style in Object.values(themeStore.themeStyles)"
            :key="style.id"
            type="button"
            class="flex items-center gap-2 p-2.5 rounded-xl border text-left transition-all duration-150 cursor-pointer"
            :class="
              themeStore.styleId === style.id
                ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 font-bold shadow-2xs'
                : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] hover:border-slate-300 dark:hover:border-slate-700'
            "
            @click="themeStore.setStyleId(style.id)"
          >
            <span class="size-3 rounded-full shrink-0 shadow-2xs" :style="{ backgroundColor: style.defaultColor }" />
            <div class="truncate text-xs text-[var(--text-primary)]">{{ style.name }}</div>
          </button>
        </div>
      </section>

      <!-- 1. 主题模式 -->
      <section>
        <div class="flex items-center gap-2 mb-3">
          <span class="text-sm font-semibold text-[var(--text-primary)]">显示模式</span>
          <span class="text-xs text-[var(--text-muted)]">自适应或固定偏好</span>
        </div>

        <div class="grid grid-cols-3 gap-2.5">
          <button
            type="button"
            class="flex flex-col items-center justify-center gap-1.5 p-3 rounded-xl border text-xs font-semibold spring-transition cursor-pointer"
            :class="
              themeStore.mode === 'light'
                ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs'
                : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:border-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)]'
            "
            @click="themeStore.setMode('light')"
          >
            <span class="text-base select-none">☀️</span>
            <span>浅色模式</span>
          </button>

          <button
            type="button"
            class="flex flex-col items-center justify-center gap-1.5 p-3 rounded-xl border text-xs font-semibold spring-transition cursor-pointer"
            :class="
              themeStore.mode === 'dark'
                ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs'
                : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:border-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)]'
            "
            @click="themeStore.setMode('dark')"
          >
            <span class="text-base select-none">🌙</span>
            <span>深色模式</span>
          </button>

          <button
            type="button"
            class="flex flex-col items-center justify-center gap-1.5 p-3 rounded-xl border text-xs font-semibold spring-transition cursor-pointer"
            :class="
              themeStore.mode === 'system'
                ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/10 text-[var(--primary-color)] shadow-xs'
                : 'border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] hover:border-[var(--text-muted)] hover:bg-[var(--bg-surface-sunken)]'
            "
            @click="themeStore.setMode('system')"
          >
            <span class="text-base select-none">💻</span>
            <span>跟随系统</span>
          </button>
        </div>
      </section>

      <!-- 2. 品牌强调色 -->
      <section>
        <div class="flex items-center justify-between mb-3">
          <div class="flex items-center gap-2">
            <BgColorsOutlined class="text-[var(--primary-color)] text-sm" />
            <span class="text-sm font-semibold text-[var(--text-primary)]">品牌强调色</span>
          </div>
          <span class="text-xs font-mono text-[var(--text-muted)]">{{ themeStore.primaryColor }}</span>
        </div>

        <div class="grid grid-cols-3 sm:grid-cols-6 gap-2">
          <button
            v-for="preset in themeStore.presets"
            :key="preset.id"
            type="button"
            class="group relative flex flex-col items-center gap-1.5 p-2 rounded-xl border spring-transition duration-200"
            :class="
              themeStore.primaryColor.toLowerCase() === preset.color.toLowerCase()
                ? 'border-[var(--primary-color)] bg-[var(--primary-color)]/5'
                : 'border-transparent hover:bg-[var(--bg-surface-sunken)]'
            "
            @click="themeStore.setPrimaryColor(preset.color)"
          >
            <div
              class="w-7 h-7 rounded-full flex items-center justify-center text-white spring-transition"
              :style="{ backgroundColor: preset.color }"
            >
              <CheckOutlined
                v-if="themeStore.primaryColor.toLowerCase() === preset.color.toLowerCase()"
                class="text-xs"
              />
            </div>
            <span class="text-[11px] text-[var(--text-secondary)] font-medium">{{ preset.name }}</span>
          </button>
        </div>
      </section>

      <!-- 3. 毛玻璃质感强度 -->
      <section>
        <div class="flex items-center justify-between mb-2">
          <span class="text-sm font-semibold text-[var(--text-primary)]">亚克力高斯模糊</span>
          <span class="text-xs text-[var(--text-muted)]">
            {{ glassOptions[currentGlassIndex]?.label }} ({{ glassOptions[currentGlassIndex]?.desc }})
          </span>
        </div>

        <div class="px-1 py-2">
          <a-slider
            v-model:value="currentGlassIndex"
            :min="0"
            :max="3"
            :step="1"
            :tooltip-open="false"
            :marks="{ 0: '无', 1: '柔和', 2: '平衡', 3: '增强' }"
          />
        </div>
      </section>

      <!-- 4. 动效与交互 -->
      <section class="space-y-4 pt-2 border-t border-[var(--border-subtle)]">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <ThunderboltOutlined class="text-[var(--primary-color)]" />
            <div>
              <div class="text-sm font-medium text-[var(--text-primary)]">界面过渡动效</div>
              <div class="text-xs text-[var(--text-muted)]">启用平滑缓动过渡动画</div>
            </div>
          </div>
          <a-switch
            :checked="themeStore.motionEnabled"
            @change="(val) => themeStore.setMotionEnabled(Boolean(val))"
          />
        </div>

        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <AppstoreOutlined class="text-[var(--primary-color)]" />
            <div>
              <div class="text-sm font-medium text-[var(--text-primary)]">紧凑视图排版</div>
              <div class="text-xs text-[var(--text-muted)]">压缩组件间距与字体行高</div>
            </div>
          </div>
          <a-switch
            :checked="themeStore.compact"
            @change="(val) => themeStore.setCompact(Boolean(val))"
          />
        </div>
      </section>

      <!-- 底部操作与重置 -->
      <div class="pt-4 flex justify-end">
        <a-button
          size="middle"
          @click="
            () => {
              themeStore.setMode('system')
              themeStore.setPrimaryColor('#6366f1')
              themeStore.setGlassIntensity('balanced')
              themeStore.setMotionEnabled(true)
              themeStore.setCompact(false)
            }
          "
        >
          恢复默认偏好
        </a-button>
      </div>
    </div>
  </a-drawer>
</template>

<style scoped>
:deep(.ant-drawer-content) {
  background: var(--bg-surface-raised);
  color: var(--text-primary);
}
:deep(.ant-drawer-header) {
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-surface-raised);
}
:deep(.ant-drawer-title) {
  color: var(--text-primary);
  font-weight: 600;
}
:deep(.ant-drawer-close) {
  color: var(--text-secondary);
}
:deep(.ant-slider-mark-text) {
  color: var(--text-muted);
  font-size: 11px;
}
</style>
