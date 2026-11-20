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

  it('描边与墨晕写成两个独立变量，与脚本的输出格式逐字一致', () => {
    const settings = useSettingsStore()
    // 描边 0.015px 是脚本在 Blink 上的默认；墨晕默认关闭，见
    // READING_SHADOW_BLUR_DEFAULT 的说明（0.75px 在分数 DPR 下会糊出灰边）
    expect(settings.readingStroke).toBe(0.015)
    expect(settings.readingShadowBlur).toBe(0)
    expect(settings.readingShadowAlpha).toBeCloseTo(0xdd / 0xff, 6)

    settings.readingStroke = 0.3
    settings.readingShadowBlur = 0.6
    settings.readingShadowAlpha = 0.2
    settings.applyReaderStyles()

    const root = document.documentElement
    // 脚本 strokeText = `${strokeValue}px currentcolor`
    expect(root.style.getPropertyValue('--reading-text-stroke')).toBe('0.3px currentcolor')
    // 脚本 getTextShadowCss(size, color) = `0 0 ${size}px ${color}`
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe('0 0 0.6px rgba(124, 124, 124, 0.2)')
    // 脚本 --fr-no-stroke，粗体与等宽字体豁免用
    expect(root.style.getPropertyValue('--reading-no-stroke')).toBe('0px transparent')
    // 两层不再合成到同一个 text-shadow 里
    expect(root.style.getPropertyValue('--reading-text-shadow-soft')).toBe('')
  })

  it('描边与墨晕超界时钳制到脚本的量程上限', () => {
    const settings = useSettingsStore()
    settings.readingStroke = 5
    settings.readingShadowBlur = 9
    settings.readingShadowAlpha = 9
    settings.applyReaderStyles()

    const root = document.documentElement
    // 脚本判断 strokeValue <= 1.0、shadowValue <= 4，超出即不输出声明
    expect(root.style.getPropertyValue('--reading-text-stroke')).toBe('1px currentcolor')
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe('0 0 4px rgba(124, 124, 124, 1)')
  })

  it('脚本量程内的存量阴影值原样保留', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({
        readingStroke: 0.34,
        readingShadowBlur: 1.4,
        readingShadowAlpha: 0.87,
        renderScale: 3,
      }),
    )
    setActivePinia(createPinia())

    const settings = useSettingsStore()
    // 脚本阴影上限是 4px，1.4 落在量程内，不再被钳
    expect(settings.readingShadowBlur).toBe(1.4)
    // 0.34 是旧版自造的描边刻度，脚本里没有这个量，回落脚本默认
    expect(settings.readingStroke).toBe(0.015)
    // 第 3 代浓度刻度就是 0~1，不能被再放大一次
    expect(settings.readingShadowAlpha).toBeCloseTo(0.87, 5)
  })

  it('浓度归零只关掉墨晕，描边仍然保留', () => {
    const settings = useSettingsStore()
    settings.readingStroke = 0.3
    settings.readingShadowBlur = 0.75
    settings.readingShadowAlpha = 0
    settings.applyReaderStyles()

    const root = document.documentElement
    // 两个独立属性：关墨晕不该顺手把描边也关掉
    expect(root.style.getPropertyValue('--reading-text-stroke')).toBe('0.3px currentcolor')
    expect(root.style.getPropertyValue('--reading-text-shadow')).toBe('none')
  })

  it('旧版的描边读数作废，只保留墨晕', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.22, readingShadowBlur: 0.6, readingShadowAlpha: 0.18 }),
    )
    setActivePinia(createPinia())

    const settings = useSettingsStore()
    // 0.22 是我们自造刻度上的读数，脚本里没有这个值，回落到脚本默认
    expect(settings.readingStroke).toBe(0.015)
    expect(settings.readingShadowBlur).toBe(0.6)
    // 纯黑阴影时代上限 0.40，换算到现在的刻度
    expect(settings.readingShadowAlpha).toBeCloseTo(0.45, 5)
  })

  it('从未动过的用户直接落到脚本口径的默认值', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.1, readingShadowBlur: 0, readingShadowAlpha: 0 }),
    )
    setActivePinia(createPinia())

    const settings = useSettingsStore()
    expect(settings.readingStroke).toBe(0.015)
    // 第 7 代起墨晕默认关闭，从没动过的人不该被留在 0.75px 的灰边里
    expect(settings.readingShadowBlur).toBe(0)
    expect(settings.readingShadowAlpha).toBeCloseTo(0xdd / 0xff, 6)
  })

  it('渲染功能上线前就存在的设置不会被当成第 1 代刻度换算', () => {
    // 这类记录没有 renderScale，三个渲染值来自合并 DEFAULT_SETTINGS，
    // 也就是当前默认。若按第 1 代（上限 0.40）换算，0.867 会算成 2.17 再钳满。
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ fontSize: 18, readingStroke: 0.015, readingShadowBlur: 0.75, readingShadowAlpha: 0xdd / 0xff }),
    )
    setActivePinia(createPinia())

    const settings = useSettingsStore()
    expect(settings.fontSize).toBe(18)
    expect(settings.readingStroke).toBe(0.015)
    // 0.015/0.75/0.867 是第 5、6 代的默认三件套，识别为「从没动过」后归零
    expect(settings.readingShadowBlur).toBe(0)
    expect(settings.readingShadowAlpha).toBeCloseTo(0xdd / 0xff, 6)
  })

  it('落在第二代默认值的用户也直接换成新默认', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.015, readingShadowBlur: 0.75, readingShadowAlpha: 0.3, renderScale: 2 }),
    )
    setActivePinia(createPinia())

    expect(useSettingsStore().readingShadowAlpha).toBeCloseTo(0xdd / 0xff, 6)
  })

  it('第二代用户自定义过的浓度按刻度换算到新上限', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.015, readingShadowBlur: 0.75, readingShadowAlpha: 0.45, renderScale: 2 }),
    )
    setActivePinia(createPinia())

    // 0.45 / 0.60 × 1.0 = 0.75
    expect(useSettingsStore().readingShadowAlpha).toBeCloseTo(0.75, 5)
  })

  it('第 4 代的描边当量同样作废', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.06, readingShadowBlur: 1.2, readingShadowAlpha: 0.92, renderScale: 4 }),
    )
    setActivePinia(createPinia())

    // 8 向硬阴影的「描边当量」不是脚本的量，一并回落
    expect(useSettingsStore().readingStroke).toBe(0.015)
  })

  it('第 5 代的描边读数也是自造刻度，迁移时回落', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.06, renderScale: 5 }),
    )
    setActivePinia(createPinia())

    expect(useSettingsStore().readingStroke).toBe(0.015)
  })

  it('第 7 代的设置不会再被缩放', () => {
    localStorage.setItem(
      'airss.settings.v1',
      JSON.stringify({ readingStroke: 0.06, renderScale: 7 }),
    )
    setActivePinia(createPinia())

    expect(useSettingsStore().readingStroke).toBe(0.06)
  })
})
