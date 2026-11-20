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
 * 字体描边与墨晕：完整移植自 F9y4ng《字体渲染（自用脚本）》416688
 * v2026.11.07.1（GPL-3.0）。不做任何改写，参数与输出都与脚本逐字对应。
 *
 * 脚本原文（`_m.js:1450-1457`）：
 *   strokeCss = strokeValue > 0 && strokeValue <= 1.0
 *     ? "-webkit-text-stroke:var(--fr-font-stroke);" : "",
 *   strokeText = `${strokeCss ? strokeValue : 0}px currentcolor`,
 *   shadowCss = shadowValue > 0 && shadowValue <= 4
 *     ? "text-shadow:var(--fr-font-shadow);" : "",
 *   shadowText = getTextShadowCss(shadowValue, shadowColor),
 *   excludeRules = `${shadowCss ? "text-shadow:none!important;" : ""}`
 *                + `${strokeCss ? "-webkit-text-stroke:0px transparent!important;" : ""}`,
 *
 * 脚本的取值函数（`_m.js:1523-1524`）：
 *   function getTextShadowCss(size, color) {
 *     if (size <= 0 || size > 4) { return "inherit" }
 *     return `0 0 ${size}px ${parseColor(color).toLowerCase()}`
 *   }
 *   function parseColor(color) {
 *     if (/^(?:#ffffffff|currentcolor)$/i.test(color)) { return "currentcolor" }
 *     return color.toUpperCase()
 *   }
 *
 * 脚本默认值（`_m.js:1390-1392`）：
 *   fontStroke: IS_REAL_GECKO ? 0.03 : IS_REAL_BLINK ? 0.015 : 0.05
 *   fontShadow: IS_REAL_GECKO ? 0.55 : IS_REAL_BLINK ? 0.75 : 0.45
 *   shadowColor: "#7C7C7CDD"
 *
 * 脚本滑杆量程（`_m.js:1653`）：
 *   描边 `min="0" max="1" step="0.001"`，阴影 `min="0" max="4" step="0.01"`
 *
 * 要点：描边就是浏览器原生的 `-webkit-text-stroke`，不换算法、不做像素对齐
 * 改写；墨晕就是 `text-shadow: 0 0 Npx <固定色>`。两者是两个独立属性，脚本
 * 也是分开输出的，不需要合成。
 */

/** 描边宽度上限，对应脚本 `max="1"`。 */
export const READING_STROKE_MAX = 1.0
/** 墨晕模糊半径上限，对应脚本 `max="4"`。 */
export const READING_SHADOW_BLUR_MAX = 4
export const READING_SHADOW_ALPHA_MAX = 1.0

/** 脚本在 Blink 内核（Chrome / Edge）上的默认描边宽度。 */
export const READING_STROKE_DEFAULT = 0.015

/**
 * 墨晕半径默认值：关闭。
 *
 * 脚本 `fontShadow` 在 Blink 上的默认是 0.75px，我们照抄过一版，实测在
 * 110% / 125% 这类分数缩放下会整片发灰，被当成「重影」报了两次。
 *
 * 原因是 Chrome 对 `text-shadow` 的模糊半径按**设备像素**量化：
 *   半径 × dpr < 约 0.8 设备像素时根本不模糊，只是把笔画原样加粗一点；
 *   一旦跨过这个门槛就变成真正的高斯模糊，向四周渗出灰雾。
 * 0.75 CSS px 在 dpr 1.0 时是 0.75（勉强没跨），在 110% 缩放下是 0.825
 * （正好跨过），所以同一套设置只有在 110% 下才明显变脏 —— 这不是设备问题。
 *
 * 实测（正文首段，`ink` 是墨量、`ring` 是笔画外的中间调灰雾，单位 %）：
 *   dpr    关墨晕          0.75px/87%        灰雾增量
 *   1.0    14.56 / 5.45    15.98 / 6.23      +0.78
 *   1.1    14.21 / 5.17    15.70 / 9.03      +3.86
 *   1.25   12.85 / 4.48    14.27 / 8.85      +4.38
 *   1.5    16.11 / 4.97    17.61 / 7.91      +2.94
 *   2.0    14.81 / 3.84    15.91 / 8.52      +4.68
 * 也就是说 0.75px 换来的 1.5 个点墨量，代价是 3~4 个点的灰雾，除了 dpr 1.0
 * 之外全是亏的。而把所有能落在阈值以下的半径（≤0.6px）实测一遍，灰雾与墨量
 * 都和无墨晕一模一样 —— **小半径没有「安全区间」，它只是完全不生效**。
 * 因此默认只能关掉；想要墨晕的人自己去滑杆上开，预览会如实显示代价。
 */
export const READING_SHADOW_BLUR_DEFAULT = 0

/**
 * 第 5、6 代的默认墨晕半径（脚本原值）。
 *
 * 只用于迁移识别：存量里等于这个数的「默认三件套」视为从没动过，落到第 7 代
 * 的关闭默认；用户自己调到别的值则原样保留。
 */
const LEGACY_SHADOW_BLUR_DEFAULT = 0.75

/**
 * 脚本默认墨晕色 `#7C7C7CDD` 的 RGB 与 alpha。
 *
 * 脚本把颜色写死在配置里，用户可以用内置取色器换任意色（含 alpha 通道）。
 * 本站只暴露 alpha 一个维度，RGB 固定为脚本的 0x7C7C7C；默认 alpha 就是
 * 0xDD / 0xFF。
 */
export const READING_SHADOW_RGB = '124, 124, 124'
export const READING_SHADOW_ALPHA_DEFAULT = 0xdd / 0xff

/** 去掉小数点后多余的 0：0.015 → "0.015"，0.7 → "0.7"，1 → "1"。 */
function px(value: number): string {
  return String(Number(value.toFixed(4)))
}

/**
 * 描边的 CSS 变量值，形如 `0.015px currentcolor`。
 *
 * 与脚本 `strokeText` 逐字一致：关闭时也照样输出 `0px currentcolor`，
 * 是否真的禁用由 CSS 里的 `-webkit-text-stroke: var(--reading-text-stroke)`
 * 和脚本同款的量程判断决定。
 */
export function strokeCss(value: number): string {
  const v = Math.max(0, Math.min(READING_STROKE_MAX, Number(value) || 0))
  return `${px(v)}px currentcolor`
}

/**
 * 墨晕的 CSS 值，形如 `0 0 0.75px rgba(124, 124, 124, 0.867)`。
 *
 * 对应脚本 `getTextShadowCss(size, color)`：半径 ≤0 或 >4 时脚本返回
 * `inherit` 且根本不输出 `text-shadow` 声明，等价于 `none`。
 */
export function shadowCss(blur: number, alpha: number): string {
  const b = Math.max(0, Math.min(READING_SHADOW_BLUR_MAX, Number(blur) || 0))
  const a = Math.max(0, Math.min(READING_SHADOW_ALPHA_MAX, Number(alpha) || 0))
  if (b <= 0 || a <= 0) return 'none'
  return `0 0 ${px(b)}px ${shadowColor(a)}`
}

/**
 * 墨晕颜色，`rgba(124, 124, 124, alpha)`。
 *
 * 抽成函数是因为三处要用同一口径：阅读正文、界面字重、设置页预览。
 */
export function shadowColor(alpha: number): string {
  const a = Math.max(0, Math.min(READING_SHADOW_ALPHA_MAX, Number(alpha) || 0))
  return `rgba(${READING_SHADOW_RGB}, ${px(a)})`
}

/**
 * 旧刻度的渲染参数换算。
 *
 * 改过几次语义，都靠 `renderScale` 认：
 *   1. 最初描边默认 0.10px、上限 0.50，阴影是纯黑、浓度上限 0.40。
 *   2. 中途一版把描边改成 0.015 量级，阴影改成「正文字色 + 浓度上限 0.60」。
 *   3. 阴影改回脚本口径，浓度上限 1.0。
 *   4. 加粗从 `-webkit-text-stroke` 换成 8 向硬阴影，量程 0 ~ 1.0（已废弃）。
 *   5. 全部回到脚本原样：`-webkit-text-stroke` + `text-shadow: 0 0 Npx
 *      rgba(124,124,124,a)`，阴影上限 4，描边上限 1。
 *   6. 第 1~5 代的描边读数全部作废，一律回到脚本默认 0.015px。
 *   7. 墨晕默认关闭：脚本原值 0.75px 在分数 DPR 下会糊出灰边（见
 *      `READING_SHADOW_BLUR_DEFAULT` 的实测表），存量里等于 0.75 的一律归零。
 *
 * 第 6 代为什么要把描边清零：前面五代的描边值都来自我们自己造的刻度（第 1 代
 * 纯黑阴影、第 4 代 8 向硬阴影的「等效当量」），没有一个是脚本的真实输出。
 * 脚本在 Blink 上的默认描边是 0.015px，浏览器会把它取整成 0，等于没有描边；
 * 而存量里的 0.34 / 0.365 这类值会真的画出 1~2 像素宽的灰圈 —— 同一段文字在
 * 脚本里没人会把滑杆拉到那儿。把它当成我们的旧刻度清掉，用户看到的才是脚本
 * 的效果。
 *
 * 墨晕半径与浓度是脚本自己的单位（0~4px、0~1），能 1:1 保留，不重置 ——
 * 例外是第 7 代：0.75 这个脚本默认值本身就会在分数 DPR 上糊出灰边，迁移时
 * 归零（见 `migrateLegacyRender` 末段）。
 * 各代默认三件套说明用户从没动过，直接换成当前默认。
 */
/** 纯黑阴影时代（第 1 代）的浓度上限 */
const BLACK_ALPHA_MAX = 0.4
/** currentColor 阴影第一版（第 2 代）的浓度上限 */
const CONTRAST_ALPHA_MAX = 0.6
const RENDER_SCALE_VERSION = 7

/** 把存量设置钳进当前可调区间：滑杆上限收窄后，旧值可能比上限还大。 */
function clampRender(stroke: number, blur: number, alpha: number) {
  return {
    stroke: Math.max(0, Math.min(READING_STROKE_MAX, Number(stroke) || 0)),
    blur: Math.max(0, Math.min(READING_SHADOW_BLUR_MAX, Number(blur) || 0)),
    alpha: Math.max(0, Math.min(READING_SHADOW_ALPHA_MAX, Number(alpha) || 0)),
  }
}

function migrateLegacyRender(initial: ReaderSettings) {
  const version = initial.renderScale ?? 0
  if (version >= RENDER_SCALE_VERSION) {
    return clampRender(initial.readingStroke, initial.readingShadowBlur, initial.readingShadowAlpha)
  }

  const isDefault = (stroke: number, blur: number, alpha: number) =>
    initial.readingStroke === stroke &&
    initial.readingShadowBlur === blur &&
    initial.readingShadowAlpha === alpha
  // 各代默认三件套。任一组合对上就说明从没动过，直接落当前默认。
  //   第 1 代 0.10 / 0 / 0（纯黑阴影，浓度上限 0.40）
  //   第 2 代 0.015 / 0.75 / 0.30（currentColor，浓度上限 0.60）
  //   第 3 代 0.015 / 0.75 / 0.87（浓度上限已放到 1.0）
  //   第 4 代 0.3 / 0.75 / 0.87（8 向硬阴影，描边当量刻度）
  //   第 5 代 0.015 / 0.75 / 0.867（脚本口径）
  // 没有 renderScale 的记录（version 0）还有两种可能：渲染功能上线前就存在的
  // 设置项（此时三值是当前默认），或用户清掉了这个字段。两种都不该走第 1 代
  // 的刻度换算 —— 那会把 0.867 当成 0.4 量程的读数，算成 2.17 再钳到满格。
  const currentDefaults = () =>
    isDefault(READING_STROKE_DEFAULT, READING_SHADOW_BLUR_DEFAULT, READING_SHADOW_ALPHA_DEFAULT)
  // 第 5、6 代的默认三件套都带 0.75 的墨晕，而第 7 代的默认是关闭，所以
  // 「默认」要对两个口径都认，否则从没动过的存量会被当成自定义保留下来。
  const legacyDefaults = () =>
    isDefault(READING_STROKE_DEFAULT, LEGACY_SHADOW_BLUR_DEFAULT, READING_SHADOW_ALPHA_DEFAULT)
  const untouched =
    version >= 5
      ? currentDefaults() || legacyDefaults()
      : version === 4
        ? isDefault(0.3, 0.75, 0.87)
        : version === 3
          ? isDefault(0.015, 0.75, 0.87)
          : version === 2
            ? isDefault(0.015, 0.75, 0.3)
            : // 第 0/1 代：0.1/0/0 是那代的默认；0.015/0.75/0.867（第 5、6 代的
              // 默认三件套）也要认，否则会被当成 0.40 量程的读数换算成 2.17 再钳满
              isDefault(0.1, 0, 0) || currentDefaults() || legacyDefaults()
  if (untouched) {
    return {
      stroke: READING_STROKE_DEFAULT,
      blur: READING_SHADOW_BLUR_DEFAULT,
      alpha: READING_SHADOW_ALPHA_DEFAULT,
    }
  }

  // 第 3 代的浓度刻度就是 0~1，与现在一致，必须 1:1 搬 ——
  // 若一律除以 0.6，用户截图里的 0.92 会被当成 1.53 再钳成满格。
  const alpha =
    version >= 3
      ? initial.readingShadowAlpha || 0
      : ((initial.readingShadowAlpha || 0) / (version === 2 ? CONTRAST_ALPHA_MAX : BLACK_ALPHA_MAX)) *
        READING_SHADOW_ALPHA_MAX

  // 第 6 代之前的描边读数都不是脚本的量：全部作废，落脚本默认 0.015px。
  // 脚本的默认描边在 Blink 上会被取整成 0（等于没开），而存量里的 0.34 / 0.365
  // 会真的画出一圈灰边 —— 那是我们自造刻度的产物，跟脚本的效果不是一件事。
  //
  // 第 7 代再把墨晕半径归零：0.75px 在 110% / 125% 这类分数缩放下会整片发灰，
  // 是用户反复报「重影」的唯一来源。用户自己调到别的半径，说明他知道自己要
  // 什么，原样保留。
  const blur =
    initial.readingShadowBlur === LEGACY_SHADOW_BLUR_DEFAULT ? READING_SHADOW_BLUR_DEFAULT : initial.readingShadowBlur || 0
  return clampRender(READING_STROKE_DEFAULT, blur, alpha)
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
  readingSmoothing: 'subpixel',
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

  // 高级字体渲染（参考 F9y4ng 油猴脚本核心物理增强算法）：全无级自由微调
  const migrated = migrateLegacyRender(initial)
  const readingStroke = ref<number>(migrated.stroke)
  const readingShadowBlur = ref<number>(migrated.blur)
  const readingShadowAlpha = ref<number>(migrated.alpha)
  const readingSmoothing = ref<FontSmoothingOption>(initial.readingSmoothing ?? 'subpixel')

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

    // 字体描边与墨晕：逐字对应脚本 416688 的 `fontAdvancedStyle` 与 `rootCss`。
    //   脚本：:is(选择器){text-shadow:var(--fr-font-shadow);-webkit-text-stroke:var(--fr-font-stroke);…}
    //         :root{--fr-font-stroke:0.015px currentcolor;--fr-font-shadow:0 0 0.75px #7c7c7cdd}
    // 两者是**两个独立属性**，脚本从不相加，这里也不合成。
    root.style.setProperty('--reading-text-stroke', strokeCss(readingStroke.value))
    root.style.setProperty('--reading-text-shadow', shadowCss(readingShadowBlur.value, readingShadowAlpha.value))
    // 脚本的 `--fr-no-stroke: 0px transparent`，用于粗体豁免与等宽字体豁免。
    root.style.setProperty('--reading-no-stroke', '0px transparent')

    // 3. 字形微调：脚本 `smoothingCss` 的四条（`_m.js:1454`）
    //    font-feature-settings / font-variant / text-rendering / shape-rendering
    //    以及 font-optical-sizing:auto; font-kerning:auto
    root.style.setProperty('--reading-font-optical', 'auto')
    root.style.setProperty('--reading-font-kerning', 'auto')
    root.style.setProperty('--reading-text-render', 'optimizeLegibility')

    // 3. 次像素平滑与抗锯齿
    const smoothMap: Record<FontSmoothingOption, string> = {
      auto: 'auto',
      subpixel: 'subpixel-antialiased',
      antialiased: 'antialiased',
    }
    root.style.setProperty('--reading-smoothing', smoothMap[readingSmoothing.value] || 'auto')

    // 全局界面字重。界面层只改字重，不套描边也不套墨晕。
    //
    // 脚本 416688 的渲染规则只作用于 `fontCSS` 命中的内容文字，且明确排除了
    // icon / symbols / 小字号图标字体；界面上的 12~13px 标签、按钮、表头在脚本
    // 里根本不会被选中。给它们加 0.75px 灰墨晕会把本来就不大的字形糊掉 ——
    // 实测同一块设置页，加墨晕时 ring 3.49，关掉后回落到 1.72。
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
      // 脚本默认档：0.015 描边 + 0.867 浓度，但不加墨晕（见默认值说明）
      readingStroke.value = READING_STROKE_DEFAULT
      readingShadowBlur.value = READING_SHADOW_BLUR_DEFAULT
      readingShadowAlpha.value = READING_SHADOW_ALPHA_DEFAULT
      readingSmoothing.value = 'subpixel'
    } else if (name === 'paper') {
      // 描边翻倍、墨晕略收
      readingStroke.value = 0.03
      readingShadowBlur.value = 0.55
      readingShadowAlpha.value = 0.867
      readingSmoothing.value = 'subpixel'
    } else if (name === 'bold') {
      // 描边加到 0.05（脚本在非 Blink 内核上的默认值），墨晕取 0.75
      readingStroke.value = 0.05
      readingShadowBlur.value = LEGACY_SHADOW_BLUR_DEFAULT
      readingShadowAlpha.value = 0.867
      readingSmoothing.value = 'subpixel'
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
