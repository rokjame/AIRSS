/**
 * 字体智能回退栈、本地 PostScript 映射、Canvas 字体探测与开源 WebFont 动态加载器。
 *
 * 结合 F9y4ng《字体渲染（自用脚本）》416688 的双语/PostScript 字体库与
 * `FontFaceSetObserver` 检测逻辑：
 * 1. 自动识别中英文名称及 PostScript 别名，避免 Windows/macOS 下回退到低质点阵字体；
 * 2. 在不支持 `queryLocalFonts` 的环境下通过 Canvas 像素指纹探测系统已装中文字体；
 * 3. 为霞鹜文楷、得意黑等开源字体提供按需 WebFont 加载。
 */

export interface FontCheckEntry {
  ch: string
  en: string
  ps: string
}

/**
 * 移植自 F9y4ng 脚本 `FONT_CHECK_LIST`，涵盖常见高品质中文字体的中英文及 PostScript 名。
 */
export const FONT_CHECK_LIST: readonly FontCheckEntry[] = [
  { ch: '微软雅黑', en: 'Microsoft YaHei UI', ps: 'MicrosoftYaHeiUI' },
  { ch: '微軟正黑體', en: 'Microsoft JhengHei', ps: 'MicrosoftJhengHeiRegular' },
  { ch: '苹方-简', en: 'PingFang SC', ps: 'PingFangSC-Regular' },
  { ch: '蘋方-繁', en: 'PingFang TC', ps: 'PingFangTC-Regular' },
  { ch: '蘋方-港', en: 'PingFang HK', ps: 'PingFangHK-Regular' },
  { ch: '更纱黑体 SC', en: 'Sarasa Gothic SC', ps: 'Sarasa-Gothic-SC-Regular' },
  { ch: '更紗黑體 TC', en: 'Sarasa Gothic TC', ps: 'Sarasa-Gothic-TC-Regular' },
  { ch: '冬青黑体简', en: 'Hiragino Sans GB', ps: 'HiraginoSansGB-Regular' },
  { ch: '兰亭黑-简', en: 'Lantinghei SC', ps: 'FZLTTHK--GBK1-0' },
  { ch: 'OPPO Sans', en: 'OPPO Sans', ps: 'OPPOSans' },
  { ch: '霞鹜文楷', en: 'LXGW WenKai', ps: 'LXGWWenKai-Regular' },
  { ch: '鸿蒙黑体', en: 'HarmonyOS Sans SC', ps: 'HarmonyOS_Sans_SC' },
  { ch: '思源黑体', en: 'Source Han Sans SC', ps: 'SourceHanSansSC-Regular' },
  { ch: '思源宋体', en: 'Source Han Serif SC', ps: 'SourceHanSerifSC-Regular' },
  { ch: '汉仪旗黑', en: 'HYQiHei', ps: 'HYQiHei-EES' },
  { ch: '文泉驿微米黑', en: 'WenQuanYi Micro Hei', ps: 'WenQuanYiMicroHei' },
  { ch: '文泉驿正黑', en: 'WenQuanYi Zen Hei', ps: 'WenQuanYiZenHei' },
  { ch: '方正舒体', en: 'FZShuTi', ps: 'FZSTK--GBK1-0' },
  { ch: '方正姚体', en: 'FZYaoti', ps: 'FZYTK--GBK1-0' },
  { ch: '华文仿宋', en: 'STFangsong', ps: 'STFangsong' },
  { ch: '华文楷体', en: 'STKaiti', ps: 'STKaiti' },
  { ch: '华文细黑', en: 'STXihei', ps: 'STXihei' },
  { ch: '圆体-简', en: 'Yuanti SC', ps: 'YuantiSC-Regular' },
  { ch: '幼圆', en: 'YouYuan', ps: 'YouYuan' },
]

/** 根据字体名匹配脚本字体表中的中英文与 PostScript 别名。 */
function findFontAliases(fontName: string): string[] {
  const normalized = fontName.trim().toLowerCase()
  const hit = FONT_CHECK_LIST.find(
    (entry) =>
      entry.ch.toLowerCase() === normalized ||
      entry.en.toLowerCase() === normalized ||
      entry.ps.toLowerCase() === normalized,
  )
  if (!hit) return []
  return Array.from(new Set([hit.en, hit.ch, hit.ps].filter(Boolean)))
}

function quoteFamily(name: string): string {
  const safe = name.replace(/["`\\]/g, '').trim()
  return safe ? `"${safe}"` : ''
}

export function buildCustomFontStack(fontName: string): string {
  const trimmed = fontName.trim()
  if (!trimmed) return 'inherit'

  const lower = trimmed.toLowerCase()
  const aliases = findFontAliases(trimmed)
  const head = Array.from(new Set([trimmed, ...aliases]))
    .map(quoteFamily)
    .filter(Boolean)
    .join(', ')

  // 1. 楷体 / 文楷类：确保包含中英文对照名、Screen 变体，并以系统楷体 (STKaiti / KaiTi) 兜底
  if (
    lower.includes('wenkai') ||
    lower.includes('文楷') ||
    lower.includes('kaiti') ||
    lower.includes('楷')
  ) {
    return `${head}, "LXGW WenKai Screen", "LXGW WenKai", "霞鹜文楷", "STKaiti", "KaiTi", "楷体", "Songti SC", serif`
  }

  // 2. 得意黑类：开源美术字体
  if (lower.includes('smiley') || lower.includes('得意黑')) {
    return `${head}, "Smiley Sans", "得意黑", "PingFang SC", "Microsoft YaHei UI", sans-serif`
  }

  // 3. 宋体 / 明朝体类：人文排版回退（优质现代宋体优先于 SimSun 点阵）
  if (
    lower.includes('song') ||
    lower.includes('宋') ||
    lower.includes('serif') ||
    lower.includes('ming')
  ) {
    return `${head}, "Source Han Serif SC", "Noto Serif CJK SC", "思源宋体", "Songti SC", "STSong", "FangSong", "SimSun", serif`
  }

  // 4. 等宽代码体
  if (
    lower.includes('mono') ||
    lower.includes('code') ||
    lower.includes('jetbrains') ||
    lower.includes('fira')
  ) {
    return `${head}, "Cascadia Code", "JetBrains Mono", "Fira Code", Menlo, Consolas, monospace`
  }

  // 5. 黑体 / 无衬线通用回退
  return `${head}, "PingFang SC", "Microsoft YaHei UI", "Hiragino Sans GB", "Microsoft YaHei", system-ui, -apple-system, BlinkMacSystemFont, sans-serif`
}

/**
 * 动态按需装载知名开源 WebFont（如霞鹜文楷、得意黑等），在无需用户手动安装系统字体的情况下即刻呈现
 */
export function ensureWebFontLoaded(fontName: string): void {
  if (typeof document === 'undefined') return
  const lower = fontName.toLowerCase()

  if (lower.includes('wenkai') || lower.includes('文楷')) {
    const id = 'webfont-lxgw-wenkai'
    if (!document.getElementById(id)) {
      const link = document.createElement('link')
      link.id = id
      link.rel = 'stylesheet'
      link.href = 'https://cdn.jsdelivr.net/npm/lxgw-wenkai-screen-webfont@1.1.0/style.css'
      document.head.appendChild(link)
    }
  } else if (lower.includes('smiley') || lower.includes('得意黑')) {
    const id = 'webfont-smiley-sans'
    if (!document.getElementById(id)) {
      const link = document.createElement('link')
      link.id = id
      link.rel = 'stylesheet'
      link.href = 'https://cdn.jsdelivr.net/npm/smiley-sans-webfont@1.0.0/style.css'
      document.head.appendChild(link)
    }
  }
}

/**
 * 移植自 F9y4ng 脚本 `FontFaceSetObserver`：利用隐藏 Canvas 的字形宽度与 FNV 像素指纹
 * 探测系统中已安装的中文字体，作为 `queryLocalFonts` 不可用时的精准兜底。
 */
export function detectInstalledFonts(candidates: readonly FontCheckEntry[] = FONT_CHECK_LIST): string[] {
  if (typeof document === 'undefined') return []
  let canvas: HTMLCanvasElement | null = null
  try {
    canvas = document.createElement('canvas')
    const width = 200
    const height = 100
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d', { willReadFrequently: true })
    if (!ctx) return []

    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    const testText = '0字i體W'
    const fallbackFont = "'Courier New',Courier,monospace"
    const fallbackUpper = fallbackFont.toUpperCase()

    const measureFingerprint = (name: string): { hash: number; fontWidth: number } | null => {
      try {
        ctx.clearRect(0, 0, width, height)
        ctx.fillStyle = '#000000'
        const isBase = fallbackUpper === name.toUpperCase()
        ctx.font = `50px ${isBase ? fallbackFont : `'${name.replace(/'/g, '')}',${fallbackFont}`}`
        ctx.fillText(testText, width / 2, height / 2)
        const metrics = ctx.measureText(testText)
        const fontWidth = (metrics.actualBoundingBoxLeft ?? 0) + (metrics.actualBoundingBoxRight ?? 0)
        const imgData = ctx.getImageData(0, 0, width, height).data
        const words = new Uint32Array(imgData.buffer, imgData.byteOffset, imgData.length >> 2)
        let hash = 0
        for (let i = 0; i < words.length; i++) {
          const px = words[i]!
          if (px !== 0) {
            hash ^= px
            hash = Math.imul(hash, 16777619)
          }
        }
        return { hash, fontWidth }
      } catch {
        return null
      }
    }

    const base = measureFingerprint(fallbackFont)
    if (!base) return []

    // 检查是否存在浏览器指纹随机噪点保护；若有则放弃探测避免误报
    ctx.clearRect(0, 0, width, height)
    ctx.fillStyle = '#123456'
    ctx.fillRect(0, 0, 50, 50)
    const noiseProbe = ctx.getImageData(0, 0, 50, 50).data
    for (let i = 4; i < noiseProbe.length; i += 4) {
      if (
        noiseProbe[i] !== noiseProbe[0] ||
        noiseProbe[i + 1] !== noiseProbe[1] ||
        noiseProbe[i + 2] !== noiseProbe[2] ||
        noiseProbe[i + 3] !== noiseProbe[3]
      ) {
        return []
      }
    }

    const installed: string[] = []
    for (const entry of candidates) {
      const probe = measureFingerprint(entry.en) ?? measureFingerprint(entry.ch)
      if (!probe) continue
      if (probe.fontWidth !== base.fontWidth || probe.hash !== base.hash) {
        installed.push(entry.ch || entry.en)
      }
    }
    return installed
  } catch {
    return []
  } finally {
    if (canvas) {
      canvas.width = 0
      canvas.height = 0
    }
  }
}
