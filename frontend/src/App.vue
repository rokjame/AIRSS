<script setup lang="ts">
/**
 * 应用外壳：注入 Ant Design ConfigProvider 主题配置，
 * 确认登录状态，再决定显示登录页还是现代化三栏界面。
 */
import { computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ConfigProvider as AConfigProvider, theme as antdTheme } from 'ant-design-vue'
import zhCN from 'ant-design-vue/es/locale/zh_CN'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'

dayjs.locale('zh-cn')

import AppShell from '@/layouts/AppShell.vue'
import { antdThemeToken } from '@/design/tokens'
import { online } from '@/pwa'
import { useSessionStore } from '@/stores/session'
import { useSettingsStore } from '@/stores/settings'
import { useThemeStore } from '@/stores/theme'

const session = useSessionStore()
const themeStore = useThemeStore()
const settings = useSettingsStore()
const route = useRoute()
const router = useRouter()

const ready = computed(() => session.status != null)
const isPublic = computed(() => Boolean(route.meta.public))

const antdThemeConfig = computed(() => {
  const algorithms = [themeStore.isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm]
  if (themeStore.compact) {
    algorithms.push(antdTheme.compactAlgorithm)
  }
  return {
    algorithm: algorithms,
    // token 与 CSS 变量同源（design/tokens.ts），必须传字面值供 antd 算法推导派生色。
    token: antdThemeToken(themeStore.primaryColor, themeStore.isDark, themeStore.styleId),
  }
})

onMounted(async () => {
  themeStore.applyDomTheme()
  settings.applyReaderStyles()
  if (session.status == null) await session.refresh()
  await guard()
})

watch(
  () => route.fullPath,
  () => void guard(),
)

watch(
  () => session.authenticated,
  () => void guard(),
)

async function guard(): Promise<void> {
  if (!ready.value) return
  if (!session.authenticated && !isPublic.value) {
    await router.replace({ name: 'login', query: { next: route.fullPath } })
    return
  }
  if (session.authenticated && isPublic.value) {
    await router.replace({ name: 'unread' })
  }
}
</script>

<template>
  <a-config-provider :theme="antdThemeConfig" :locale="zhCN">
    <div class="h-full bg-[var(--bg-surface)] text-[var(--text-primary)]">
      <div v-if="!ready" class="grid h-full place-items-center text-sm text-[var(--text-muted)]">
        <div class="flex flex-col items-center gap-3">
          <div class="w-8 h-8 border-2 border-primary border-t-transparent rounded-full animate-spin"></div>
          <span>正在连接…</span>
        </div>
      </div>

      <template v-else>
        <!-- 断网时全局提示：不做阻断，已缓存的文章仍可阅读 -->
        <div
          v-if="!online"
          class="fixed inset-x-0 top-0 z-50 bg-amber-500/90 backdrop-blur-sm px-4 py-1 text-center text-xs font-medium text-black shadow"
          data-testid="offline-banner"
        >
          当前处于离线状态，只能查看已缓存的文章
        </div>

        <RouterView v-if="isPublic" />
        <AppShell v-else>
          <RouterView />
        </AppShell>
      </template>
    </div>
  </a-config-provider>
</template>
