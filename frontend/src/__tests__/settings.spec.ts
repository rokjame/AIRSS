import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { useSettingsStore } from '../stores/settings'

describe('useSettingsStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
  })

  it('初始状态具备默认排版参数', () => {
    const settings = useSettingsStore()
    expect(settings.fontSize).toBe(17)
    expect(settings.lineHeight).toBe(1.7)
    expect(settings.measure).toBe(68)
    expect(settings.fontFamily).toBe('sans')
    expect(settings.autoMarkRead).toBe(true)
    expect(settings.autoFetchFullText).toBe(true)
    expect(settings.aiTargetLanguage).toBe('zh-CN')
    expect(settings.chineseVariant).toBe('original')
  })

  it('修改字号时同步更新 documentElement CSS 变量', () => {
    const settings = useSettingsStore()
    settings.fontSize = 20
    settings.applyReaderStyles()

    const rootVal = document.documentElement.style.getPropertyValue('--reading-font-size')
    expect(rootVal).toBe('20px')
  })

  it('恢复默认设置时还原初始值', () => {
    const settings = useSettingsStore()
    settings.fontSize = 22
    settings.lineHeight = 2.0
    settings.resetDefaults()

    expect(settings.fontSize).toBe(17)
    expect(settings.lineHeight).toBe(1.7)
    expect(settings.chineseVariant).toBe('original')
  })

  it('支持简繁转换模式切换与智能偏好记忆', () => {
    const settings = useSettingsStore()
    // 默认 original
    expect(settings.chineseVariant).toBe('original')

    // 针对繁体文本切换，智能进入 simplified
    settings.toggleChineseVariant('這是一篇繁體中文')
    expect(settings.chineseVariant).toBe('simplified')

    // 再次点击切换为 traditional
    settings.toggleChineseVariant()
    expect(settings.chineseVariant).toBe('traditional')

    // 再次点击回到 original
    settings.toggleChineseVariant()
    expect(settings.chineseVariant).toBe('original')

    // 针对简体文本切换，智能进入 traditional -> simplified -> original 全生命周期三态切换
    settings.toggleChineseVariant('这是一篇简体中文')
    expect(settings.chineseVariant).toBe('traditional')

    settings.toggleChineseVariant()
    expect(settings.chineseVariant).toBe('simplified')

    settings.toggleChineseVariant()
    expect(settings.chineseVariant).toBe('original')
  })

  it('支持字重、字间距、段间距与自定义字体等排版参数配置与 CSS 变量注入', () => {
    const settings = useSettingsStore()
    expect(settings.fontWeight).toBe(400)
    expect(settings.letterSpacing).toBe('normal')
    expect(settings.uiFontWeight).toBe('medium')

    settings.fontWeight = 500
    settings.letterSpacing = 'wide'
    settings.paragraphSpacing = 1.5
    settings.uiFontWeight = 'semibold'
    settings.fontFamily = 'custom'
    settings.customFont = '霞鹜文楷'
    settings.applyReaderStyles()

    const root = document.documentElement
    expect(root.style.getPropertyValue('--reading-font-weight')).toBe('500')
    expect(root.style.getPropertyValue('--reading-letter-spacing')).toBe('0.03em')
    expect(root.style.getPropertyValue('--reading-paragraph-spacing')).toBe('1.5em')
    expect(root.style.getPropertyValue('--ui-font-weight')).toBe('600')
    expect(root.style.getPropertyValue('--reading-font-family')).toContain('霞鹜文楷')
  })

  it('支持字体渲染增强参数配置并注入 text-stroke 与 text-shadow CSS 变量', () => {
    const settings = useSettingsStore()
    expect(settings.readingStroke).toBe(0.10)
    expect(settings.readingShadowBlur).toBe(0)
    expect(settings.readingShadowAlpha).toBe(0)

    settings.readingStroke = 0.25
    settings.readingShadowBlur = 1.2
    settings.readingShadowAlpha = 0.20
    settings.applyReaderStyles()

    const root = document.documentElement
    expect(root.style.getPropertyValue('--reading-text-stroke')).toBe('0.25px currentColor')
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe('0 0 1.2px rgba(0, 0, 0, 0.20)')
  })
})
