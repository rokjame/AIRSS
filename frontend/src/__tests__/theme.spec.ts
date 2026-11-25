import { setActivePinia, createPinia } from 'pinia'
import { describe, it, expect, beforeEach } from 'vitest'
import { useThemeStore, ACCENT_PRESETS, GLASS_PRESETS } from '../stores/theme'

describe('Theme Store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    document.documentElement.className = ''
  })

  it('initializes with default settings', () => {
    const theme = useThemeStore()
    expect(theme.mode).toBe('system')
    expect(theme.primaryColor).toBe('#6366f1')
    expect(theme.glassIntensity).toBe('balanced')
    expect(theme.motionEnabled).toBe(true)
  })

  it('switches between light and dark mode', () => {
    const theme = useThemeStore()
    theme.setMode('dark')
    expect(theme.mode).toBe('dark')
    expect(theme.isDark).toBe(true)
    expect(document.documentElement.classList.contains('dark')).toBe(true)

    theme.setMode('light')
    expect(theme.mode).toBe('light')
    expect(theme.isDark).toBe(false)
    expect(document.documentElement.classList.contains('dark')).toBe(false)
  })

  it('updates primary accent color', () => {
    const theme = useThemeStore()
    const auroraGreen = ACCENT_PRESETS.find(p => p.id === 'aurora-green')!.color
    theme.setPrimaryColor(auroraGreen)
    expect(theme.primaryColor).toBe(auroraGreen)
    expect(document.documentElement.style.getPropertyValue('--primary-color')).toBe(auroraGreen)
  })

  it('adjusts glassmorphism blur and alpha presets', () => {
    const theme = useThemeStore()
    theme.setGlassIntensity('deep')
    expect(theme.glassIntensity).toBe('deep')
    expect(document.documentElement.style.getPropertyValue('--glass-blur')).toBe(GLASS_PRESETS.deep.blur)

    theme.setGlassIntensity('none')
    expect(theme.glassIntensity).toBe('none')
    expect(document.documentElement.style.getPropertyValue('--glass-blur')).toBe('0px')
  })

  it('toggles motion preference and reflects on DOM', () => {
    const theme = useThemeStore()
    theme.setMotionEnabled(false)
    expect(theme.motionEnabled).toBe(false)
    expect(document.documentElement.classList.contains('reduce-motion')).toBe(true)

    theme.setMotionEnabled(true)
    expect(theme.motionEnabled).toBe(true)
    expect(document.documentElement.classList.contains('reduce-motion')).toBe(false)
  })

  it('persists preferences to localStorage', () => {
    const theme = useThemeStore()
    theme.setMode('dark')
    theme.setPrimaryColor('#f97316')
    theme.setGlassIntensity('soft')

    const raw = localStorage.getItem('airss.theme.v1')
    expect(raw).toBeTruthy()
    const parsed = JSON.parse(raw!)
    expect(parsed.mode).toBe('dark')
    expect(parsed.primaryColor).toBe('#f97316')
    expect(parsed.glassIntensity).toBe('soft')
  })

  it('supports theme styles including Chinese aesthetic presets', () => {
    const theme = useThemeStore()
    expect(theme.styleId).toBe('modern')

    theme.setStyleId('chinese')
    expect(theme.styleId).toBe('chinese')
    expect(theme.primaryColor).toBe('#b93a26')
    expect(document.documentElement.style.getPropertyValue('--primary-color')).toBe('#b93a26')

    const raw = localStorage.getItem('airss.theme.v1')
    expect(JSON.parse(raw!).styleId).toBe('chinese')
  })

  // ThemeDrawer 是动态 import 的，全量并发跑时首屏 transform 会超过默认 5s，这里单独放宽。
  it('ThemeDrawer 正式名称渲染：浅色模式与深色模式替代中二文案', async () => {
    const { mount } = await import('@vue/test-utils')
    const ThemeDrawer = (await import('../components/ThemeDrawer.vue')).default
    const wrapper = mount(ThemeDrawer, {
      props: { open: true },
      global: {
        stubs: {
          ADrawer: { template: '<div><slot /></div>' },
          ASlider: true,
          ASwitch: true,
        },
      },
    })
    expect(wrapper.text()).toContain('浅色模式')
    expect(wrapper.text()).toContain('深色模式')
    expect(wrapper.text()).not.toContain('浅色明朗')
    expect(wrapper.text()).not.toContain('深色极客')
  }, 20000)
})
