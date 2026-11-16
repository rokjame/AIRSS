/**
 * 字体智能回退栈与开源 WebFont 动态按需加载器。
 * 解决 Windows/Mac 下未安装特定第三方字体时回退成生硬系统黑体的问题，
 * 支持霞鹜文楷、得意黑、思源宋体等常见开源字体的免配置即刻呈现。
 */

export function buildCustomFontStack(fontName: string): string {
  const trimmed = fontName.trim()
  if (!trimmed) return 'inherit'

  const lower = trimmed.toLowerCase()

  // 1. 楷体 / 文楷类：确保包含中英文对照名、Screen 变体，并以系统楷体 (STKaiti / KaiTi) 兜底
  if (
    lower.includes('wenkai') ||
    lower.includes('文楷') ||
    lower.includes('kaiti') ||
    lower.includes('楷')
  ) {
    return `"${trimmed}", "LXGW WenKai", "LXGW WenKai Screen", "霞鹜文楷", "STKaiti", "KaiTi", "楷体", "Songti SC", serif`
  }

  // 2. 得意黑类：开源美术字体
  if (lower.includes('smiley') || lower.includes('得意黑')) {
    return `"${trimmed}", "Smiley Sans", "得意黑", "PingFang SC", "Microsoft YaHei", sans-serif`
  }

  // 3. 宋体 / 明朝体类：人文排版回退
  if (
    lower.includes('song') ||
    lower.includes('宋') ||
    lower.includes('serif') ||
    lower.includes('ming')
  ) {
    return `"${trimmed}", "Source Han Serif SC", "思源宋体", "Songti SC", "STSong", "SimSun", "宋体", serif`
  }

  // 4. 等宽代码体
  if (
    lower.includes('mono') ||
    lower.includes('code') ||
    lower.includes('jetbrains') ||
    lower.includes('fira')
  ) {
    return `"${trimmed}", "Fira Code", "JetBrains Mono", "Cascadia Code", "Consolas", monospace`
  }

  // 5. 黑体 / 无衬线通用回退
  return `"${trimmed}", -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif`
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
