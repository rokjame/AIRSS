import { defineStore } from 'pinia'
import { ref, watch } from 'vue'

import { readerFontStacks } from '@/design/tokens'
import { type ChineseVariant, detectVariant } from '@/utils/chinese'
import { buildCustomFontStack, ensureWebFontLoaded } from '@/utils/font'

export type ReaderFontFamily = 'sans' | 'serif' | 'kaiti' | 'mono' | 'custom'
export type LetterSpacingOption = 'tight' | 'normal' | 'wide' | 'wider'
export type UiFontWeightOption = 'normal' | 'medium' | 'semibold'
export type FontSmoothingOption = 'auto' | 'subpixel' | 'antialiased'
/**
 * 正文对齐方式。
 *
 * `justify` 只在段末不是最后一行时拉齐两端，中文长段落看起来更整齐；但它对
 * 中英混排的空格处理依赖浏览器，短段落容易出现夸张的字符间距，所以默认仍是
 * 左对齐 —— 想整齐的人自己开。
 */
export type TextAlignOption = 'left' | 'justify'

/** 首行缩进上限（em）。中文习惯缩两个字符，留一倍余量给喜欢大缩进的人。 */
export const READING_INDENT_MAX = 4

/**
 * 字体渲染与清晰度增强算法（移植并优化自 F9y4ng《字体渲染（自用脚本）》416688 v2026.11.07.1）。
 *
 * 原脚本在 2020 年 1x 屏上使用 `-webkit-text-stroke` 搭配固定灰色阴影
 * `0 0 0.75px #7C7C7CDD`，在现代高分缩放（125%/150%/200%）与深色模式下会产生
 * 两类典型劣化：
 *   1. **毛刺**：Chromium/Skia 对非零 `-webkit-text-stroke` 会切入矢量路径描边，
 *      绕开 DirectWrite 字形网格对齐，在笔画拐角与斜线产生 ClearType 彩色锯齿尖刺；
 *   2. **虚浮**：`0.75px` 在 1.25x+ 缩放下跨越 0.8 设备像素量化阈值触发高斯模糊，
 *      且写死的 `#7C7C7C` 灰色会在深色模式白字周围泛出明显灰雾。
 *
 * 改进后的渲染算法保留脚本的核心思路（微墨增浓、边缘柔化、系统级抗锯齿、
 * 动态粗体/代码/数学公式豁免），并改用以下零毛刺物理实现：
 *   - 全面禁用破坏字形的 `-webkit-text-stroke`（恒输出 `0px transparent`）；
 *   - **笔画增浓**改为次阈值微墨层（`0 0 0.01px color-mix(in srgb, currentcolor X%, transparent)`）：
 *     半径严格低于所有 DPR 的高斯扩散门槛，仅原地夯实边缘像素覆盖率，不增加外溢灰雾、
 *     不增加 ClearType 彩边；且随 `currentcolor` 自适应浅/深色背景（深色模式自动按 0.55×
 *     光学衰减，抵消白字黑底的辐射膨胀错觉）；
 *   - **边缘墨晕**同样基于 `currentcolor` 自适应混合并柔和限制等效透明度，告别暗色泛灰；
 *   - **抗锯齿平滑**：默认 `'auto'` 严格对齐原脚本逻辑——仅在 macOS 启用
 *     `-webkit-font-smoothing: antialiased` 与 `-moz-osx-font-smoothing: grayscale`，
 *     Windows/Linux 保持原生 DirectWrite ClearType 不强行覆写。
 */

/** 笔画增浓强度上限。 */
export const READING_STROKE_MAX = 1.0
/** 墨晕模糊半径上限，对应脚本 `max="4"`。 */
export const READING_SHADOW_BLUR_MAX = 4
export const READING_SHADOW_ALPHA_MAX = 1.0

/** 默认笔画增浓强度：对应亮色 28% / 深色 15% 微墨夯实，清透锐利无毛刺。 */
export const READING_STROKE_DEFAULT = 0.2

/** 默认墨晕半径：关闭（无多余外溢灰雾）。 */
export const READING_SHADOW_BLUR_DEFAULT = 0

/** 默认墨晕透明度（用户主动开启墨晕时的初始柔和浓度）。 */
export const READING_SHADOW_ALPHA_DEFAULT = 0.3

/** 第 5~7 代沿用的脚本原值，用于识别并无感迁移存量默认配置。 */
const LEGACY_BLINK_STROKE_DEFAULT = 0.015
const LEGACY_SHADOW_BLUR_DEFAULT = 0.75
const LEGACY_SHADOW_ALPHA_HEX_DD = 0xdd / 0xff

/** 去掉小数点后多余的 0：0.015 → "0.015"，0.7 → "0.7"，1 → "1"。 */
function px(value: number): string {
  return String(Number(value.toFixed(4)))
}

function clamp(value: number, min: number, max: number): number {
  const num = Number(value)
  if (!Number.isFinite(num)) return min
  return Math.max(min, Math.min(max, num))
}

function currentColorMix(opacity: number): string {
  const alpha = clamp(opacity, 0, 1)
  if (alpha >= 0.995) return 'currentcolor'
  const pct = Math.round(alpha * 1000) / 10
  return `color-mix(in srgb, currentcolor ${px(pct)}%, transparent)`
}

/**
 * 判断当前是否处于 macOS / Apple 平台（与脚本的 OS 判定一致）。
 */
export function isApplePlatform(): boolean {
  if (typeof navigator === 'undefined') return false
  const platform = `${navigator.platform || ''} ${navigator.userAgent || ''}`
  return /Mac|iPhone|iPad|iPod/i.test(platform)
}

/**
 * 解析操作系统感知的抗锯齿平滑属性。
 *
 * 与原脚本 `fontSmooth` 一致：默认 `'auto'` 仅在 macOS 注入
 * `-webkit-font-smoothing: antialiased` 与 `-moz-osx-font-smoothing: grayscale`，
 * Windows/Linux 保留原生 ClearType/FreeType 渲染。
 */
export function resolveFontSmoothing(
  option: FontSmoothingOption,
  applePlatform: boolean = isApplePlatform(),
): { webkit: string; moz: string } {
  if (option === 'antialiased') {
    return { webkit: 'antialiased', moz: 'grayscale' }
  }
  if (option === 'subpixel') {
    return { webkit: 'subpixel-antialiased', moz: 'auto' }
  }
  return applePlatform ? { webkit: 'antialiased', moz: 'grayscale' } : { webkit: 'auto', moz: 'auto' }
}

/**
 * 描边 CSS 值：现恒返回 `0px transparent`，杜绝 Chromium/Skia 矢量路径描边引起的毛刺；
 * 笔画增浓改由 `shadowCss` 内的次阈值微墨层实现。
 */
export function strokeCss(_value?: number): string {
  return '0px transparent'
}

export interface ShadowRenderOptions {
  /** 笔画增浓强度 (0 ~ 1.0) */
  stroke?: number
  /** 是否为深色主题（自动衰减光学膨胀） */
  dark?: boolean
  /** 当前正文字重；≥ 600 时自动触发粗体豁免，不再叠加增浓层 */
  fontWeight?: number
  /** 强制作为粗体豁免元素计算（仅保留柔和墨晕，去除增浓层） */
  boldExempt?: boolean
}

/**
 * 计算自适应 `text-shadow` 渲染层（次阈值微墨增浓 + 可选墨晕柔化）。
 */
export function shadowCss(blur: number, alpha: number, options: ShadowRenderOptions = {}): string {
  const layers: string[] = []
  const dark = Boolean(options.dark)
  const isBold = Boolean(options.boldExempt) || (options.fontWeight ?? 400) >= 600

  // 1. 次阈值微墨增浓层（0.01px 严格低于所有 DPR 的模糊阈值，仅夯实笔画核心）
  if (!isBold) {
    const s = clamp(options.stroke ?? 0, 0, READING_STROKE_MAX)
    if (s > 0) {
      const weight = s * 1.4 * (dark ? 0.55 : 1)
      const primary = Math.min(1, weight)
      if (primary > 0.005) {
        layers.push(`0 0 0.01px ${currentColorMix(primary)}`)
      }
      if (weight > 1.005) {
        const secondary = Math.min(1, weight - 1)
        layers.push(`0 0 0.01px ${currentColorMix(secondary)}`)
      }
    }
  }

  // 2. 可选纸墨边缘柔化层（随 currentcolor 自适应，彻底消除暗色灰雾）
  const b = clamp(blur, 0, READING_SHADOW_BLUR_MAX)
  const a = clamp(alpha, 0, READING_SHADOW_ALPHA_MAX)
  if (b > 0 && a > 0) {
    const bloomOpacity = Math.min(0.65, a * (dark ? 0.35 : 0.55))
    layers.push(`0 0 ${px(b)}px ${currentColorMix(bloomOpacity)}`)
  }

  return layers.length > 0 ? layers.join(', ') : 'none'
}

/**
 * 粗体元素（标题、b/strong、th、dt 及动态探测字重 ≥600）专用的阴影输出：
 * 豁免增浓层，仅保留可选的边缘柔化。
 */
export function boldShadowCss(blur: number, alpha: number, dark: boolean = false): string {
  return shadowCss(blur, alpha, { dark, boldExempt: true })
}

/**
 * 返回基于 `currentcolor` 混合的墨晕颜色字符串（保留导出供组件与测试使用）。
 */
export function shadowColor(alpha: number): string {
  return currentColorMix(alpha)
}

/** 纯黑阴影时代（第 1 代）的浓度上限 */
const BLACK_ALPHA_MAX = 0.4
/** currentColor 阴影第一版（第 2 代）的浓度上限 */
const CONTRAST_ALPHA_MAX = 0.6
const RENDER_SCALE_VERSION = 8

/** 把存量设置钳进当前可调区间：滑杆上限收窄后，旧值可能比上限还大。 */
function clampRender(
  stroke: number,
  blur: number,
  alpha: number,
  smoothing: FontSmoothingOption = 'auto',
) {
  return {
    stroke: clamp(stroke, 0, READING_STROKE_MAX),
    blur: clamp(blur, 0, READING_SHADOW_BLUR_MAX),
    alpha: clamp(alpha, 0, READING_SHADOW_ALPHA_MAX),
    smoothing,
  }
}

function approxEqual(a: number | undefined, b: number, eps: number = 1e-3): boolean {
  return typeof a === 'number' && Math.abs(a - b) < eps
}

function migrateLegacyRender(initial: ReaderSettings) {
  const version = initial.renderScale ?? 0
  const rawSmoothing = initial.readingSmoothing ?? 'auto'
  if (version >= RENDER_SCALE_VERSION) {
    return clampRender(initial.readingStroke, initial.readingShadowBlur, initial.readingShadowAlpha, rawSmoothing)
  }

  const isDefault = (stroke: number, blur: number, alpha: number) =>
    approxEqual(initial.readingStroke, stroke, 1e-4) &&
    approxEqual(initial.readingShadowBlur, blur, 1e-4) &&
    approxEqual(initial.readingShadowAlpha, alpha, 1e-3)

  const currentV8Defaults = () =>
    isDefault(READING_STROKE_DEFAULT, READING_SHADOW_BLUR_DEFAULT, READING_SHADOW_ALPHA_DEFAULT)
  const v7Defaults = () =>
    isDefault(LEGACY_BLINK_STROKE_DEFAULT, 0, LEGACY_SHADOW_ALPHA_HEX_DD)
  const v56Defaults = () =>
    isDefault(LEGACY_BLINK_STROKE_DEFAULT, LEGACY_SHADOW_BLUR_DEFAULT, LEGACY_SHADOW_ALPHA_HEX_DD)

  const untouched =
    version >= 7
      ? currentV8Defaults() || v7Defaults() || v56Defaults()
      : version >= 5
        ? currentV8Defaults() || v56Defaults()
        : version === 4
          ? isDefault(0.3, 0.75, 0.87)
          : version === 3
            ? isDefault(0.015, 0.75, 0.87)
            : version === 2
              ? isDefault(0.015, 0.75, 0.3)
              : isDefault(0.1, 0, 0) || currentV8Defaults() || v7Defaults() || v56Defaults()

  const migratedSmoothing: FontSmoothingOption = rawSmoothing === 'subpixel' ? 'auto' : rawSmoothing

  if (untouched) {
    return {
      stroke: READING_STROKE_DEFAULT,
      blur: READING_SHADOW_BLUR_DEFAULT,
      alpha: READING_SHADOW_ALPHA_DEFAULT,
      smoothing: migratedSmoothing,
    }
  }

  // 识别第 7 代预设「纸墨质感」「清晰加重」，平滑升级到第 8 代对应预设
  if (version >= 6 && isDefault(0.03, 0.55, LEGACY_SHADOW_ALPHA_HEX_DD)) {
    return { stroke: 0.35, blur: 0.35, alpha: 0.3, smoothing: migratedSmoothing }
  }
  if (version >= 6 && isDefault(0.05, 0.75, LEGACY_SHADOW_ALPHA_HEX_DD)) {
    return { stroke: 0.55, blur: 0.45, alpha: 0.4, smoothing: migratedSmoothing }
  }

  const rawAlpha =
    version >= 3
      ? initial.readingShadowAlpha || 0
      : ((initial.readingShadowAlpha || 0) / (version === 2 ? CONTRAST_ALPHA_MAX : BLACK_ALPHA_MAX)) *
        READING_SHADOW_ALPHA_MAX
  const alpha = approxEqual(rawAlpha, LEGACY_SHADOW_ALPHA_HEX_DD) ? READING_SHADOW_ALPHA_DEFAULT : rawAlpha

  // 0.75px 是早期写死的默认墨晕，曾在分数 DPR 下导致灰雾，迁移时归零；其余自定义值保留
  const blur = approxEqual(initial.readingShadowBlur, LEGACY_SHADOW_BLUR_DEFAULT, 1e-4)
    ? READING_SHADOW_BLUR_DEFAULT
    : initial.readingShadowBlur || 0

  let stroke = Number(initial.readingStroke) || 0
  if (stroke > 0) {
    if (version < 6) {
      stroke = READING_STROKE_DEFAULT
    } else if (stroke < 0.15) {
      // 将第 6/7 代在 0.015~0.1 区间内的微调换算到第 8 代微墨增浓刻度
      stroke = Math.min(1, Math.round((0.15 + stroke * 3) * 100) / 100)
    }
  }

  return clampRender(stroke, blur, alpha, migratedSmoothing)
}
/**
 * 正文显示方式。
 *
 * `rendered` 是抽取正文后按本站排版渲染；`webpage` 是把原网页整页快照塞进
 * iframe，保留原站的布局与配图。原网页模式不执行脚本（安全边界见
 * `airss/feed/webpage.py`），所以纯前端渲染的站点会显示不完整。
 */
export type ReaderViewMode = 'rendered' | 'webpage'

export interface ReaderSettings {
  fontSize: number
  lineHeight: number
  measure: number
  fontFamily: ReaderFontFamily
  customFont: string
  fontWeight: number
  letterSpacing: LetterSpacingOption
  paragraphSpacing: number
  /**
   * 首行缩进 (0 ~ 4em，单位是「字符宽」)。
   *
   * 默认 0 —— 中文出版物的确有缩两字的习惯，但站内文章大量是「小标题 + 短段」
   * 的网文结构，段落之间还有段落间距，再缩进就会显得两头都空。想要传统排版
   * 的人自己开到 2em。`em` 而不是 `px` 才能跟着字号一起缩放。
   */
  readingIndent: number
  /** 正文对齐方式，默认左对齐（`justify` 见 `TextAlignOption` 的说明） */
  readingAlign: TextAlignOption
  uiFontWeight: UiFontWeightOption
  /**
   * 字体描边宽度 (0 ~ 1.0px)，直接对应 `-webkit-text-stroke` 的 px。
   *
   * 移植自脚本 416688 的 `fontStroke`，滑杆量程与步进都和脚本一致
   * （`min=0 max=1 step=0.001`）。默认 0.015 就是脚本在 Blink 内核上的默认值。
   */
  readingStroke: number
  /** 墨晕模糊半径 (0 ~ 4px，0 为关闭)，对应脚本 `fontShadow`；默认 0.75 */
  readingShadowBlur: number
  /** 墨晕浓度 (0 ~ 1.0)；默认 0.867，对应脚本 #7C7C7CDD 的 0xDD/0xFF */
  readingShadowAlpha: number
  /** 兼容旧版阴影配置 */
  readingShadow?: string
  /** 描边/阴影刻度的版本号，用于把旧版放大的数值换算回来 */
  renderScale?: number | undefined
  readingSmoothing: FontSmoothingOption
  autoMarkRead: boolean
  autoFetchFullText: boolean
  /**
   * 已读条目在列表里淡出。
   *
   * 默认关闭：淡出能让人一眼扫出未读，但也有人靠扫列表确认自己读过什么，
   * 默认替所有人调暗是越界的。
   */
  fadeRead: boolean
  /** 正文显示方式。默认 rendered（抽取后按本站排版渲染）。 */
  readerViewMode: ReaderViewMode
  aiTargetLanguage: string
  aiDetailedSummary: boolean
  aiStreamCitations: boolean
  chineseVariant: ChineseVariant
}

const STORAGE_KEY = 'airss.settings.v1'

const DEFAULT_SETTINGS: ReaderSettings = {
  fontSize: 17,
  lineHeight: 1.7,
  measure: 68,
  fontFamily: 'sans',
  customFont: '',
  fontWeight: 400,
  letterSpacing: 'normal',
  paragraphSpacing: 1.25,
  readingIndent: 0,
  readingAlign: 'left',
  uiFontWeight: 'medium',
  readingStroke: READING_STROKE_DEFAULT,
  readingShadowBlur: READING_SHADOW_BLUR_DEFAULT,
  readingShadowAlpha: READING_SHADOW_ALPHA_DEFAULT,
  readingSmoothing: 'auto',
  autoMarkRead: true,
  autoFetchFullText: true,
  fadeRead: false,
  readerViewMode: 'rendered',
  aiTargetLanguage: 'zh-CN',
  aiDetailedSummary: false,
  aiStreamCitations: true,
  chineseVariant: 'original',
}

/**
 * 读取本地设置。
 *
 * `renderScale` 必须来自存储本身而不是 DEFAULT_SETTINGS：默认值里带着当前
 * 版本号，合并后老数据就会显得「已迁移」，缩放逻辑再也不触发。
 */
function loadInitialSettings(): ReaderSettings {
  if (typeof window === 'undefined') return { ...DEFAULT_SETTINGS, renderScale: RENDER_SCALE_VERSION }
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return { ...DEFAULT_SETTINGS, renderScale: RENDER_SCALE_VERSION }
    const parsed = JSON.parse(raw) as Partial<ReaderSettings>
    return { ...DEFAULT_SETTINGS, ...parsed, renderScale: parsed.renderScale }
  } catch {
    return { ...DEFAULT_SETTINGS, renderScale: RENDER_SCALE_VERSION }
  }
}

export const useSettingsStore = defineStore('settings', () => {
  const initial = loadInitialSettings()

  const fontSize = ref<number>(initial.fontSize)
  const lineHeight = ref<number>(initial.lineHeight)
  const measure = ref<number>(initial.measure)
  const fontFamily = ref<ReaderFontFamily>(initial.fontFamily)
  const customFont = ref<string>(initial.customFont ?? '')
  const fontWeight = ref<number>(initial.fontWeight ?? 400)
  const letterSpacing = ref<LetterSpacingOption>(initial.letterSpacing ?? 'normal')
  const paragraphSpacing = ref<number>(initial.paragraphSpacing ?? 1.25)
  const readingIndent = ref<number>(initial.readingIndent ?? 0)
  const readingAlign = ref<TextAlignOption>(initial.readingAlign ?? 'left')
  const uiFontWeight = ref<UiFontWeightOption>(initial.uiFontWeight ?? 'medium')

  // 高级字体渲染（移植并优化自 F9y4ng 脚本 416688）：无毛刺微墨增浓 + 自适应抗锯齿
  const migrated = migrateLegacyRender(initial)
  const readingStroke = ref<number>(migrated.stroke)
  const readingShadowBlur = ref<number>(migrated.blur)
  const readingShadowAlpha = ref<number>(migrated.alpha)
  const readingSmoothing = ref<FontSmoothingOption>(migrated.smoothing)

  const autoMarkRead = ref<boolean>(initial.autoMarkRead)
  const autoFetchFullText = ref<boolean>(initial.autoFetchFullText ?? true)
  const fadeRead = ref<boolean>(initial.fadeRead ?? false)
  const readerViewMode = ref<ReaderViewMode>(initial.readerViewMode ?? 'rendered')
  const aiTargetLanguage = ref<string>(initial.aiTargetLanguage)
  const aiDetailedSummary = ref<boolean>(initial.aiDetailedSummary)
  const aiStreamCitations = ref<boolean>(initial.aiStreamCitations)
  const chineseVariant = ref<ChineseVariant>(initial.chineseVariant ?? 'original')
  const initialVariant = ref<'simplified' | 'traditional'>('simplified')

  function applyReaderStyles() {
    if (typeof document === 'undefined') return
    const root = document.documentElement
    root.style.setProperty('--reading-font-size', `${fontSize.value}px`)
    root.style.setProperty('--reading-leading', String(lineHeight.value))
    root.style.setProperty('--reading-measure', `${measure.value}ch`)

    // 阅读字体栈
    if (fontFamily.value === 'custom' && customFont.value.trim()) {
      ensureWebFontLoaded(customFont.value)
      root.style.setProperty('--reading-font-family', buildCustomFontStack(customFont.value))
    } else {
      if (fontFamily.value === 'kaiti') {
        ensureWebFontLoaded('kaiti')
      }
      root.style.setProperty('--reading-font-family', readerFontStacks[fontFamily.value] || readerFontStacks.sans)
    }

    // 正文字重、字间距与段间距
    root.style.setProperty('--reading-font-weight', String(fontWeight.value))
    const spacingMap: Record<LetterSpacingOption, string> = {
      tight: '-0.02em',
      normal: '0',
      wide: '0.03em',
      wider: '0.06em',
    }
    root.style.setProperty('--reading-letter-spacing', spacingMap[letterSpacing.value] || '0')
    root.style.setProperty('--reading-paragraph-spacing', `${paragraphSpacing.value}em`)

    // 段落首行缩进与对齐。缩进用 em，字号变大时缩进同步变宽。
    const indent = Math.max(0, Math.min(READING_INDENT_MAX, Number(readingIndent.value) || 0))
    root.style.setProperty('--reading-indent', indent > 0 ? `${px(indent)}em` : '0')
    root.style.setProperty('--reading-align', readingAlign.value === 'justify' ? 'justify' : 'left')

    // 字体渲染：
    //   - 禁用破坏 DirectWrite/Skia 网格对齐的矢量描边（恒为 0px transparent）
    //   - 笔画增浓与可选墨晕全部通过次阈值 currentcolor 微墨层输出，浅/深主题各自独立计算
    //   - 粗体元素（或用户正文字重 ≥600）使用豁免变量，只保留可选柔化，不再叠加强化层
    root.style.setProperty('--reading-text-stroke', strokeCss(readingStroke.value))
    root.style.setProperty('--reading-no-stroke', '0px transparent')
    root.style.setProperty(
      '--reading-text-shadow',
      shadowCss(readingShadowBlur.value, readingShadowAlpha.value, {
        stroke: readingStroke.value,
        dark: false,
        fontWeight: fontWeight.value,
      }),
    )
    root.style.setProperty(
      '--reading-text-shadow-dark',
      shadowCss(readingShadowBlur.value, readingShadowAlpha.value, {
        stroke: readingStroke.value,
        dark: true,
        fontWeight: fontWeight.value,
      }),
    )
    root.style.setProperty(
      '--reading-bold-text-shadow',
      boldShadowCss(readingShadowBlur.value, readingShadowAlpha.value, false),
    )
    root.style.setProperty(
      '--reading-bold-text-shadow-dark',
      boldShadowCss(readingShadowBlur.value, readingShadowAlpha.value, true),
    )

    // 字形微调：对齐原脚本 `smoothingCss`
    root.style.setProperty('--reading-font-optical', 'auto')
    root.style.setProperty('--reading-font-kerning', 'auto')
    root.style.setProperty('--reading-text-render', 'optimizeLegibility')

    // 系统感知抗锯齿：仅 macOS 默认开启 antialiased/grayscale，Windows/Linux 保持原生 ClearType
    const smoothing = resolveFontSmoothing(readingSmoothing.value)
    root.style.setProperty('--reading-smoothing', smoothing.webkit)
    root.style.setProperty('--reading-moz-smoothing', smoothing.moz)

    const uiSmoothing = resolveFontSmoothing('auto')
    root.style.setProperty('--ui-smoothing', uiSmoothing.webkit)
    root.style.setProperty('--ui-moz-smoothing', uiSmoothing.moz)

    // 全局界面字重。界面层只改字重，不套描边也不套墨晕。
    root.setAttribute('data-ui-weight', uiFontWeight.value)
    const uiWeightMap: Record<UiFontWeightOption, string> = {
      normal: '400',
      medium: '500',
      semibold: '600',
    }
    root.style.setProperty('--ui-font-weight', uiWeightMap[uiFontWeight.value] || '500')
  }

  function applyPreset(name: 'clean' | 'crisp' | 'paper' | 'bold') {
    if (name === 'clean') {
      readingStroke.value = 0
      readingShadowBlur.value = 0
      readingShadowAlpha.value = 0
      readingSmoothing.value = 'auto'
    } else if (name === 'crisp') {
      // 锐利推荐档：28% 浅色 / 15% 深色微墨夯实，零外溢灰雾，零毛刺
      readingStroke.value = READING_STROKE_DEFAULT
      readingShadowBlur.value = READING_SHADOW_BLUR_DEFAULT
      readingShadowAlpha.value = READING_SHADOW_ALPHA_DEFAULT
      readingSmoothing.value = 'auto'
    } else if (name === 'paper') {
      // 纸墨质感：增强笔画实体感并辅以超微边缘柔化
      readingStroke.value = 0.35
      readingShadowBlur.value = 0.35
      readingShadowAlpha.value = 0.3
      readingSmoothing.value = 'auto'
    } else if (name === 'bold') {
      // 浓墨加重：高对比深墨笔画，适合偏细屏幕或细体字
      readingStroke.value = 0.55
      readingShadowBlur.value = 0.45
      readingShadowAlpha.value = 0.4
      readingSmoothing.value = 'auto'
    }
  }

  function persist() {
    if (typeof localStorage === 'undefined') return
    const state: ReaderSettings = {
      fontSize: fontSize.value,
      lineHeight: lineHeight.value,
      measure: measure.value,
      fontFamily: fontFamily.value,
      customFont: customFont.value,
      fontWeight: fontWeight.value,
      letterSpacing: letterSpacing.value,
      paragraphSpacing: paragraphSpacing.value,
      readingIndent: readingIndent.value,
      readingAlign: readingAlign.value,
      uiFontWeight: uiFontWeight.value,
      readingStroke: readingStroke.value,
      readingShadowBlur: readingShadowBlur.value,
      readingShadowAlpha: readingShadowAlpha.value,
      renderScale: RENDER_SCALE_VERSION,
      readingSmoothing: readingSmoothing.value,
      autoMarkRead: autoMarkRead.value,
      autoFetchFullText: autoFetchFullText.value,
      fadeRead: fadeRead.value,
      readerViewMode: readerViewMode.value,
      aiTargetLanguage: aiTargetLanguage.value,
      aiDetailedSummary: aiDetailedSummary.value,
      aiStreamCitations: aiStreamCitations.value,
      chineseVariant: chineseVariant.value,
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state))
  }

  watch(
    [
      fontSize,
      lineHeight,
      measure,
      fontFamily,
      customFont,
      fontWeight,
      letterSpacing,
      paragraphSpacing,
      readingIndent,
      readingAlign,
      uiFontWeight,
      readingStroke,
      readingShadowBlur,
      readingShadowAlpha,
      readingSmoothing,
      autoMarkRead,
      autoFetchFullText,
      fadeRead,
      readerViewMode,
      aiTargetLanguage,
      aiDetailedSummary,
      aiStreamCitations,
      chineseVariant,
    ],
    () => {
      persist()
      applyReaderStyles()
    },
    { immediate: true, flush: 'sync' },
  )

  function toggleChineseVariant(sampleText?: string) {
    if (chineseVariant.value === 'original') {
      const detected = sampleText ? detectVariant(sampleText) : 'unknown'
      if (detected === 'traditional') {
        initialVariant.value = 'simplified'
        chineseVariant.value = 'simplified'
      } else {
        initialVariant.value = 'traditional'
        chineseVariant.value = 'traditional'
      }
    } else if (initialVariant.value === 'traditional') {
      if (chineseVariant.value === 'traditional') {
        chineseVariant.value = 'simplified'
      } else {
        chineseVariant.value = 'original'
      }
    } else {
      if (chineseVariant.value === 'simplified') {
        chineseVariant.value = 'traditional'
      } else {
        chineseVariant.value = 'original'
      }
    }
  }

  function setChineseVariant(variant: ChineseVariant) {
    chineseVariant.value = variant
  }

  function resetDefaults() {
    fontSize.value = DEFAULT_SETTINGS.fontSize
    lineHeight.value = DEFAULT_SETTINGS.lineHeight
    measure.value = DEFAULT_SETTINGS.measure
    fontFamily.value = DEFAULT_SETTINGS.fontFamily
    customFont.value = DEFAULT_SETTINGS.customFont
    fontWeight.value = DEFAULT_SETTINGS.fontWeight
    letterSpacing.value = DEFAULT_SETTINGS.letterSpacing
    paragraphSpacing.value = DEFAULT_SETTINGS.paragraphSpacing
    readingIndent.value = DEFAULT_SETTINGS.readingIndent
    readingAlign.value = DEFAULT_SETTINGS.readingAlign
    uiFontWeight.value = DEFAULT_SETTINGS.uiFontWeight
    readingStroke.value = DEFAULT_SETTINGS.readingStroke
    readingShadowBlur.value = DEFAULT_SETTINGS.readingShadowBlur
    readingShadowAlpha.value = DEFAULT_SETTINGS.readingShadowAlpha
    readingSmoothing.value = DEFAULT_SETTINGS.readingSmoothing
    autoMarkRead.value = DEFAULT_SETTINGS.autoMarkRead
    autoFetchFullText.value = DEFAULT_SETTINGS.autoFetchFullText
    fadeRead.value = DEFAULT_SETTINGS.fadeRead
    readerViewMode.value = DEFAULT_SETTINGS.readerViewMode
    aiTargetLanguage.value = DEFAULT_SETTINGS.aiTargetLanguage
    aiDetailedSummary.value = DEFAULT_SETTINGS.aiDetailedSummary
    aiStreamCitations.value = DEFAULT_SETTINGS.aiStreamCitations
    chineseVariant.value = DEFAULT_SETTINGS.chineseVariant
  }

  return {
    fontSize,
    lineHeight,
    measure,
    fontFamily,
    customFont,
    fontWeight,
    letterSpacing,
    paragraphSpacing,
    readingIndent,
    readingAlign,
    uiFontWeight,
    readingStroke,
    readingShadowBlur,
    readingShadowAlpha,
    readingSmoothing,
    autoMarkRead,
    autoFetchFullText,
    fadeRead,
    readerViewMode,
    aiTargetLanguage,
    aiDetailedSummary,
    aiStreamCitations,
    chineseVariant,
    toggleChineseVariant,
    setChineseVariant,
    applyReaderStyles,
    applyPreset,
    resetDefaults,
  }
})
