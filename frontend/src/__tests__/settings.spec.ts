import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import {
  boldShadowCss,
  READING_SHADOW_ALPHA_DEFAULT,
  READING_SHADOW_BLUR_DEFAULT,
  READING_STROKE_DEFAULT,
  resolveFontSmoothing,
  shadowCss,
  strokeCss,
  useSettingsStore,
} from '../stores/settings'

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
    settings.readingIndent = 2
    settings.readingAlign = 'justify'
    settings.resetDefaults()

    expect(settings.fontSize).toBe(17)
    expect(settings.lineHeight).toBe(1.7)
    expect(settings.readingIndent).toBe(0)
    expect(settings.readingAlign).toBe('left')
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
    expect(settings.readingIndent).toBe(0)
    expect(settings.readingAlign).toBe('left')

    settings.fontWeight = 500
    settings.letterSpacing = 'wide'
    settings.paragraphSpacing = 1.5
    settings.readingIndent = 2
    settings.readingAlign = 'justify'
    settings.uiFontWeight = 'semibold'
    settings.fontFamily = 'custom'
    settings.customFont = '霞鹜文楷'
    settings.applyReaderStyles()

    const root = document.documentElement
    expect(root.style.getPropertyValue('--reading-font-weight')).toBe('500')
    expect(root.style.getPropertyValue('--reading-letter-spacing')).toBe('0.03em')
    expect(root.style.getPropertyValue('--reading-paragraph-spacing')).toBe('1.5em')
    expect(root.style.getPropertyValue('--reading-indent')).toBe('2em')
    expect(root.style.getPropertyValue('--reading-align')).toBe('justify')
    expect(root.style.getPropertyValue('--ui-font-weight')).toBe('600')
    expect(root.style.getPropertyValue('--reading-font-family')).toContain('霞鹜文楷')
  })

  it('首行缩进为 0 时写成 0，超界时钳到上限', () => {
    const settings = useSettingsStore()
    settings.applyReaderStyles()
    expect(document.documentElement.style.getPropertyValue('--reading-indent')).toBe('0')

    // 中文习惯两字，但滑杆允许到 4em；超过就按上限
    settings.readingIndent = 99
    settings.applyReaderStyles()
    expect(document.documentElement.style.getPropertyValue('--reading-indent')).toBe('4em')
  })

  it('默认采用零毛刺次阈值微墨渲染与浅深主题双通道变量', () => {
    const settings = useSettingsStore()
    expect(settings.readingStroke).toBe(READING_STROKE_DEFAULT)
    expect(settings.readingShadowBlur).toBe(READING_SHADOW_BLUR_DEFAULT)
    expect(settings.readingShadowAlpha).toBe(READING_SHADOW_ALPHA_DEFAULT)
    expect(settings.readingSmoothing).toBe('auto')

    const root = document.documentElement
    // 禁用破坏 ClearType 网格对齐的矢量描边，恒输出 0px transparent
    expect(strokeCss(settings.readingStroke)).toBe('0px transparent')
    expect(root.style.getPropertyValue('--reading-text-stroke')).toBe('0px transparent')
    expect(root.style.getPropertyValue('--reading-no-stroke')).toBe('0px transparent')

    // 浅色默认 0.20 -> 0.01px currentcolor 28%；深色自动按 0.55x 衰减防膨胀 -> 15.4%
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe(
      '0 0 0.01px color-mix(in srgb, currentcolor 28%, transparent)',
    )
    expect(root.style.getPropertyValue('--reading-text-shadow-dark')).toBe(
      '0 0 0.01px color-mix(in srgb, currentcolor 15.4%, transparent)',
    )
    // 默认不加模糊墨晕，粗体豁免阴影为 none
    expect(root.style.getPropertyValue('--reading-bold-text-shadow')).toBe('none')
    expect(root.style.getPropertyValue('--reading-bold-text-shadow-dark')).toBe('none')
  })

  it('墨晕开启时随 currentcolor 混合且正文字重 ≥600 自动豁免增浓层', () => {
    const settings = useSettingsStore()
    settings.readingStroke = 0.35
    settings.readingShadowBlur = 0.35
    settings.readingShadowAlpha = 0.3
    settings.applyReaderStyles()

    const root = document.documentElement
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe(
      '0 0 0.01px color-mix(in srgb, currentcolor 49%, transparent), 0 0 0.35px color-mix(in srgb, currentcolor 16.5%, transparent)',
    )
    expect(root.style.getPropertyValue('--reading-bold-text-shadow')).toBe(
      '0 0 0.35px color-mix(in srgb, currentcolor 16.5%, transparent)',
    )

    // 正文字重升至 600 时，普通文本变量同样自动剥离微墨增浓层
    settings.fontWeight = 600
    settings.applyReaderStyles()
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe(
      '0 0 0.35px color-mix(in srgb, currentcolor 16.5%, transparent)',
    )
    expect(boldShadowCss(0.35, 0.3, true)).toBe(
      '0 0 0.35px color-mix(in srgb, currentcolor 10.5%, transparent)',
    )
  })

  it('增浓与墨晕超界时安全钳制，透明度归零时不输出墨晕层', () => {
    const settings = useSettingsStore()
    settings.readingStroke = 5
    settings.readingShadowBlur = 9
    settings.readingShadowAlpha = 9
    settings.applyReaderStyles()

    const root = document.documentElement
    expect(root.style.getPropertyValue('--reading-text-stroke')).toBe('0px transparent')
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe(
      '0 0 0.01px currentcolor, 0 0 0.01px color-mix(in srgb, currentcolor 40%, transparent), 0 0 4px color-mix(in srgb, currentcolor 55%, transparent)',
    )

    expect(shadowCss(0.45, 0, { stroke: 0.2 })).toBe(
      '0 0 0.01px color-mix(in srgb, currentcolor 28%, transparent)',
    )
  })

  it('系统感知抗锯齿平滑：macOS 启用灰度/antialiased，Windows/Linux 保持原生', () => {
    expect(resolveFontSmoothing('auto', true)).toEqual({ webkit: 'antialiased', moz: 'grayscale' })
    expect(resolveFontSmoothing('auto', false)).toEqual({ webkit: 'auto', moz: 'auto' })
    expect(resolveFontSmoothing('subpixel', true)).toEqual({ webkit: 'subpixel-antialiased', moz: 'auto' })
    expect(resolveFontSmoothing('antialiased', false)).toEqual({ webkit: 'antialiased', moz: 'grayscale' })
  })

  it('旧版未改动或默认预设均无感升级至第 8 代无毛刺算法', () => {
    // 1. 第 7 代默认三件套（0.015 / 0 / 0.867 / subpixel）-> 第 8 代锐利默认
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({
        readingStroke: 0.015,
        readingShadowBlur: 0,
        readingShadowAlpha: 0xdd / 0xff,
        readingSmoothing: 'subpixel',
        renderScale: 7,
      }),
    )
    setActivePinia(createPinia())
    let s = useSettingsStore()
    expect(s.readingStroke).toBe(READING_STROKE_DEFAULT)
    expect(s.readingShadowBlur).toBe(0)
    expect(s.readingShadowAlpha).toBe(READING_SHADOW_ALPHA_DEFAULT)
    expect(s.readingSmoothing).toBe('auto')

    // 2. 第 5/6 代默认（0.015 / 0.75 / 0.867）-> 第 8 代锐利默认
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({
        readingStroke: 0.015,
        readingShadowBlur: 0.75,
        readingShadowAlpha: 0xdd / 0xff,
        renderScale: 6,
      }),
    )
    setActivePinia(createPinia())
    s = useSettingsStore()
    expect(s.readingStroke).toBe(READING_STROKE_DEFAULT)
    expect(s.readingShadowBlur).toBe(0)

    // 3. 第 7 代「纸墨质感」预设 -> 第 8 代「纸墨质感」预设
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({
        readingStroke: 0.03,
        readingShadowBlur: 0.55,
        readingShadowAlpha: 0xdd / 0xff,
        renderScale: 7,
      }),
    )
    setActivePinia(createPinia())
    s = useSettingsStore()
    expect(s.readingStroke).toBe(0.35)
    expect(s.readingShadowBlur).toBe(0.35)
    expect(s.readingShadowAlpha).toBe(0.3)

    // 4. 用户主动设为 0 的极简偏好原样保留
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({
        readingStroke: 0,
        readingShadowBlur: 0,
        readingShadowAlpha: 0,
        readingSmoothing: 'antialiased',
        renderScale: 7,
      }),
    )
    setActivePinia(createPinia())
    s = useSettingsStore()
    expect(s.readingStroke).toBe(0)
    expect(s.readingSmoothing).toBe('antialiased')
  })

  it('第 7 代自定义微调读数按平滑曲线升级，第 8 代保持原值', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.06, readingShadowBlur: 1.4, readingShadowAlpha: 0.87, renderScale: 7 }),
    )
    setActivePinia(createPinia())
    let s = useSettingsStore()
    expect(s.readingStroke).toBe(0.33)
    expect(s.readingShadowBlur).toBe(1.4)
    expect(s.readingShadowAlpha).toBeCloseTo(0.87, 5)

    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.42, readingShadowBlur: 0.3, readingShadowAlpha: 0.5, renderScale: 8 }),
    )
    setActivePinia(createPinia())
    s = useSettingsStore()
    expect(s.readingStroke).toBe(0.42)
    expect(s.readingShadowBlur).toBe(0.3)
    expect(s.readingShadowAlpha).toBe(0.5)
  })
})
