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
  uiFontWeight: UiFontWeightOption
  /** 笔画描边加厚微调 (0 ~ 0.50px 无级微调，默认 0.10px 解决 Windows 偏细发虚) */
  readingStroke: number
  /** 墨晕模糊半径 (0 ~ 2.0px 无级微调，0 为关闭纯净实心) */
  readingShadowBlur: number
  /** 墨晕透明度 (0 ~ 0.40 无级微调，0 为关闭) */
  readingShadowAlpha: number
  /** 兼容旧版阴影配置 */
  readingShadow?: string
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
  uiFontWeight: 'medium',
  readingStroke: 0.10,
  readingShadowBlur: 0,
  readingShadowAlpha: 0,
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

function loadInitialSettings(): ReaderSettings {
  if (typeof window === 'undefined') return { ...DEFAULT_SETTINGS }
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return { ...DEFAULT_SETTINGS }
    return { ...DEFAULT_SETTINGS, ...JSON.parse(raw) }
  } catch {
    return { ...DEFAULT_SETTINGS }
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
  const uiFontWeight = ref<UiFontWeightOption>(initial.uiFontWeight ?? 'medium')

  // 高级字体渲染（参考 F9y4ng 油猴脚本核心物理增强算法）：全无级自由微调
  const readingStroke = ref<number>(
    typeof initial.readingStroke === 'number' ? initial.readingStroke : 0.10,
  )
  const readingShadowBlur = ref<number>(
    typeof initial.readingShadowBlur === 'number'
      ? initial.readingShadowBlur
      : initial.readingShadow === 'soft'
      ? 0.4
      : initial.readingShadow === 'deep'
      ? 0.6
      : 0,
  )
  const readingShadowAlpha = ref<number>(
    typeof initial.readingShadowAlpha === 'number'
      ? initial.readingShadowAlpha
      : initial.readingShadow === 'soft'
      ? 0.12
      : initial.readingShadow === 'deep'
      ? 0.20
      : 0,
  )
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

    // 高级字体物理渲染引擎（参考 F9y4ng 油猴脚本 416688 核心物理增强算法）：
    // 1. 物理笔画加厚：解决 Windows 及 Chromium 下中文字体过细、发虚问题
    const strokeVal = Math.max(0, Math.min(0.50, Number(readingStroke.value) || 0))
    root.style.setProperty(
      '--reading-text-stroke',
      strokeVal > 0 ? `${strokeVal.toFixed(2)}px currentColor` : '0px',
    )

    // 2. 墨晕柔化（纯正弥散，绝无偏移 offset，彻底告别浮雕式硬圈阴影）
    const blurVal = Math.max(0, Math.min(2.0, Number(readingShadowBlur.value) || 0))
    const alphaVal = Math.max(0, Math.min(0.40, Number(readingShadowAlpha.value) || 0))
    if (blurVal > 0 && alphaVal > 0) {
      root.style.setProperty(
        '--reading-text-shadow',
        `0 0 ${blurVal.toFixed(1)}px rgba(0, 0, 0, ${alphaVal.toFixed(2)})`,
      )
    } else {
      root.style.setProperty('--reading-text-shadow', 'none')
    }

    // 3. 次像素平滑与抗锯齿
    const smoothMap: Record<FontSmoothingOption, string> = {
      auto: 'auto',
      subpixel: 'subpixel-antialiased',
      antialiased: 'antialiased',
    }
    root.style.setProperty('--reading-smoothing', smoothMap[readingSmoothing.value] || 'auto')

    // 全局界面字重与厚重清晰度增强
    root.setAttribute('data-ui-weight', uiFontWeight.value)
    const uiWeightMap: Record<UiFontWeightOption, { weight: string; stroke: string; shadow: string }> = {
      normal: { weight: '400', stroke: '0px', shadow: 'none' },
      medium: { weight: '500', stroke: '0.12px currentColor', shadow: 'none' },
      semibold: { weight: '600', stroke: '0.22px currentColor', shadow: 'none' },
    }
    const uiCfg = uiWeightMap[uiFontWeight.value] || uiWeightMap.medium
    root.style.setProperty('--ui-font-weight', uiCfg.weight)
    root.style.setProperty('--ui-text-stroke', uiCfg.stroke)
    root.style.setProperty('--ui-text-shadow', uiCfg.shadow)
  }

  function applyPreset(name: 'clean' | 'crisp' | 'paper' | 'bold') {
    if (name === 'clean') {
      readingStroke.value = 0
      readingShadowBlur.value = 0
      readingShadowAlpha.value = 0
      readingSmoothing.value = 'auto'
    } else if (name === 'crisp') {
      readingStroke.value = 0.10
      readingShadowBlur.value = 0
      readingShadowAlpha.value = 0
      readingSmoothing.value = 'subpixel'
    } else if (name === 'paper') {
      readingStroke.value = 0.12
      readingShadowBlur.value = 0.4
      readingShadowAlpha.value = 0.12
      readingSmoothing.value = 'subpixel'
    } else if (name === 'bold') {
      readingStroke.value = 0.22
      readingShadowBlur.value = 0.6
      readingShadowAlpha.value = 0.18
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
      uiFontWeight: uiFontWeight.value,
      readingStroke: readingStroke.value,
      readingShadowBlur: readingShadowBlur.value,
      readingShadowAlpha: readingShadowAlpha.value,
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
