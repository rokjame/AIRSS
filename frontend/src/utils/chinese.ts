/**
 * 简繁中文无缝转换工具库。
 *
 * 基于 OpenCC 权威规范字符映射字典，支持纯文本与富文本 HTML 标签穿透安全转换，
 * 绝不损坏 HTML 标签属性、链接、样式或特殊实体编码。
 */
import { S2T_PAIRS, T2S_PAIRS } from './chineseDict'

export type ChineseVariant = 'original' | 'simplified' | 'traditional'

const s2tMap = new Map<string, string>()
const t2sMap = new Map<string, string>()

// 构造简体 -> 繁体规范映射
for (let i = 0; i < S2T_PAIRS.length; i += 2) {
  const s = S2T_PAIRS[i]
  const t = S2T_PAIRS[i + 1]
  if (s && t) {
    s2tMap.set(s, t)
  }
}

// 构造繁体 -> 简体规范映射
for (let i = 0; i < T2S_PAIRS.length; i += 2) {
  const t = T2S_PAIRS[i]
  const s = T2S_PAIRS[i + 1]
  if (t && s) {
    t2sMap.set(t, s)
  }
}

/**
 * 将普通文本转换为繁体中文
 */
export function toTraditional(text: string): string {
  if (!text) return ''
  let result = ''
  for (const ch of text) {
    result += s2tMap.get(ch) ?? ch
  }
  return result
}

/**
 * 将普通文本转换为简体中文
 */
export function toSimplified(text: string): string {
  if (!text) return ''
  let result = ''
  for (const ch of text) {
    result += t2sMap.get(ch) ?? ch
  }
  return result
}

/**
 * 根据指定模式转换普通文本
 */
export function convertText(text: string | null | undefined, mode: ChineseVariant): string {
  if (!text || mode === 'original') return text ?? ''
  return mode === 'traditional' ? toTraditional(text) : toSimplified(text)
}

/**
 * 安全转换 HTML 富文本：
 * 绝不破坏 HTML 标签、属性、href 链接、图片地址、内联脚本及实体编码
 */
export function convertHtml(html: string | null | undefined, mode: ChineseVariant): string {
  if (!html || mode === 'original') return html ?? ''
  const converter = mode === 'traditional' ? toTraditional : toSimplified
  return html.replace(
    /(<(?:script|style)[^>]*>[\s\S]*?<\/(?:script|style)>)|(<[^>]+>)|(&[a-zA-Z0-9#]+;)|([^<&]+)/g,
    (_match, scriptOrStyle, tag, entity, text) => {
      if (scriptOrStyle) return scriptOrStyle
      if (tag) return tag
      if (entity) return entity
      return converter(text)
    },
  )
}

/**
 * 智能判定一段文本的繁简特征
 */
export function detectVariant(text: string): 'traditional' | 'simplified' | 'unknown' {
  if (!text) return 'unknown'
  let tCount = 0
  let sCount = 0
  for (const ch of text) {
    if (t2sMap.has(ch) && t2sMap.get(ch) !== ch && !s2tMap.has(ch)) {
      tCount++
    } else if (s2tMap.has(ch) && s2tMap.get(ch) !== ch && !t2sMap.has(ch)) {
      sCount++
    }
  }
  if (tCount > sCount) return 'traditional'
  if (sCount > tCount) return 'simplified'
  return 'unknown'
}
