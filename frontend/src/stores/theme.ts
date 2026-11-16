import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

import { installDesignTokens, THEME_STYLES } from '@/design/tokens'

export type ThemeMode = 'light' | 'dark' | 'system'
export type GlassIntensity = 'none' | 'soft' | 'balanced' | 'deep'

export interface AccentColorPreset {
  id: string
  name: string
  color: string
}

export const ACCENT_PRESETS: AccentColorPreset[] = [
  { id: 'electric-indigo', name: '灵动靛蓝', color: '#6366f1' },
  { id: 'cinnabar-red', name: '朱砂丹红', color: '#b93a26' },
  { id: 'geek-blue', name: '极客蓝', color: '#1677ff' },
  { id: 'aurora-green', name: '竹青绿', color: '#059669' },
  { id: 'amber-gold', name: '流光金', color: '#d97706' },
  { id: 'phantom-purple', name: '幻影紫', color: '#8b5cf6' },
  { id: 'parchment-brown', name: '咖啡暖褐', color: '#854d0e' },
  { id: 'ice-cyan', name: '极地冰蓝', color: '#0284c7' },
  { id: 'sunset-orange', name: '暖阳橙', color: '#f97316' },
  { id: 'rose-pink', name: '樱花粉', color: '#ec4899' },
]

export const GLASS_PRESETS: Record<GlassIntensity, { blur: string; bgAlphaLight: number; bgAlphaDark: number }> = {
  none: { blur: '0px', bgAlphaLight: 0.98, bgAlphaDark: 0.98 },
  soft: { blur: '8px', bgAlphaLight: 0.88, bgAlphaDark: 0.82 },
  balanced: { blur: '16px', bgAlphaLight: 0.75, bgAlphaDark: 0.68 },
  deep: { blur: '24px', bgAlphaLight: 0.60, bgAlphaDark: 0.50 },
}

const STORAGE_KEY = 'airss.theme.v1'

interface PersistedTheme {
  mode: ThemeMode
  primaryColor: string
  glassIntensity: GlassIntensity
  motionEnabled: boolean
  compact: boolean
  styleId: string
}

function getInitialState(): PersistedTheme {
  const fallback: PersistedTheme = {
    mode: 'system',
    primaryColor: '#6366f1',
    glassIntensity: 'balanced',
    motionEnabled: true,
    compact: false,
    styleId: 'modern',
  }

  if (typeof window === 'undefined') return fallback

  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as Partial<PersistedTheme>
    return {
      mode: parsed.mode && ['light', 'dark', 'system'].includes(parsed.mode) ? parsed.mode : fallback.mode,
      primaryColor: typeof parsed.primaryColor === 'string' ? parsed.primaryColor : fallback.primaryColor,
      glassIntensity: parsed.glassIntensity && ['none', 'soft', 'balanced', 'deep'].includes(parsed.glassIntensity)
        ? parsed.glassIntensity
        : fallback.glassIntensity,
      motionEnabled: typeof parsed.motionEnabled === 'boolean' ? parsed.motionEnabled : fallback.motionEnabled,
      compact: typeof parsed.compact === 'boolean' ? parsed.compact : fallback.compact,
      styleId: typeof parsed.styleId === 'string' && THEME_STYLES[parsed.styleId] ? parsed.styleId : fallback.styleId,
    }
  } catch {
    return fallback
  }
}

export const useThemeStore = defineStore('theme', () => {
  const initial = getInitialState()

  const mode = ref<ThemeMode>(initial.mode)
  const primaryColor = ref<string>(initial.primaryColor)
  const glassIntensity = ref<GlassIntensity>(initial.glassIntensity)
  const motionEnabled = ref<boolean>(initial.motionEnabled)
  const compact = ref<boolean>(initial.compact)
  const styleId = ref<string>(initial.styleId || 'modern')

  const systemPrefersDark = ref<boolean>(
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-color-scheme: dark)').matches
      : false
  )

  if (typeof window !== 'undefined' && window.matchMedia) {
    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')
    const handler = (e: MediaQueryListEvent) => {
      systemPrefersDark.value = e.matches
    }
    if (mediaQuery.addEventListener) {
      mediaQuery.addEventListener('change', handler)
    } else if (mediaQuery.addListener) {
      mediaQuery.addListener(handler)
    }
  }

  const isDark = computed(() => {
    if (mode.value === 'dark') return true
    if (mode.value === 'light') return false
    return systemPrefersDark.value
  })

  function applyDomTheme() {
    if (typeof document === 'undefined') return
    const root = document.documentElement
    if (isDark.value) {
      root.classList.add('dark')
    } else {
      root.classList.remove('dark')
    }

    // 设计系统的语义色/字体/缓动/圆角从这里统一注入 :root（唯一真值在 design/tokens.ts）。
    // 之后叠加的三项属于用户偏好层，不会污染设计决策层。
    installDesignTokens(root, isDark.value, styleId.value)

    const glass = GLASS_PRESETS[glassIntensity.value]
    root.style.setProperty('--primary-color', primaryColor.value)
    root.style.setProperty('--glass-blur', glass.blur)
    root.style.setProperty('--glass-alpha', String(isDark.value ? glass.bgAlphaDark : glass.bgAlphaLight))

    if (!motionEnabled.value) {
      root.classList.add('reduce-motion')
    } else {
      root.classList.remove('reduce-motion')
    }
  }

  function persist() {
    if (typeof localStorage === 'undefined') return
    const state: PersistedTheme = {
      mode: mode.value,
      primaryColor: primaryColor.value,
      glassIntensity: glassIntensity.value,
      motionEnabled: motionEnabled.value,
      compact: compact.value,
      styleId: styleId.value,
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state))
  }

  function syncAll() {
    persist()
    applyDomTheme()
  }

  function setMode(newMode: ThemeMode) {
    mode.value = newMode
    syncAll()
  }

  function setPrimaryColor(color: string) {
    primaryColor.value = color
    syncAll()
  }

  function setStyleId(newStyleId: string) {
    if (!THEME_STYLES[newStyleId]) return
    styleId.value = newStyleId
    const preset = THEME_STYLES[newStyleId]
    if (preset?.defaultColor) {
      primaryColor.value = preset.defaultColor
    }
    syncAll()
  }

  function setGlassIntensity(intensity: GlassIntensity) {
    glassIntensity.value = intensity
    syncAll()
  }

  function setMotionEnabled(enabled: boolean) {
    motionEnabled.value = enabled
    syncAll()
  }

  function setCompact(val: boolean) {
    compact.value = val
    syncAll()
  }

  watch([mode, primaryColor, glassIntensity, motionEnabled, compact, styleId, isDark], () => {
    syncAll()
  }, { immediate: true, flush: 'sync' })

  const drawerVisible = ref<boolean>(false)

  function openDrawer() {
    drawerVisible.value = true
  }

  function closeDrawer() {
    drawerVisible.value = false
  }

  return {
    mode,
    isDark,
    primaryColor,
    glassIntensity,
    motionEnabled,
    compact,
    styleId,
    drawerVisible,
    presets: ACCENT_PRESETS,
    themeStyles: THEME_STYLES,
    glassPresets: GLASS_PRESETS,
    openDrawer,
    closeDrawer,
    setMode,
    setPrimaryColor,
    setStyleId,
    setGlassIntensity,
    setMotionEnabled,
    setCompact,
    applyDomTheme,
  }
})
