import { describe, expect, it } from 'vitest'

import { excerptAround, highlightSegments } from '@/utils/highlight'

describe('highlightSegments', () => {
  it('空查询时原样返回一段', () => {
    expect(highlightSegments('标题内容', '')).toEqual([{ text: '标题内容', match: false }])
    expect(highlightSegments('标题内容', '   ')).toEqual([{ text: '标题内容', match: false }])
  })

  it('空文本返回空数组', () => {
    expect(highlightSegments('', 'x')).toEqual([])
  })

  it('切出命中与未命中的段落', () => {
    const segments = highlightSegments('Anthropic 发布新模型', 'Anthropic')
    expect(segments[0]).toEqual({ text: 'Anthropic', match: true })
    expect(segments[1]?.match).toBe(false)
    expect(segments.map((s) => s.text).join('')).toBe('Anthropic 发布新模型')
  })

  it('匹配不区分大小写但保留原文大小写', () => {
    const segments = highlightSegments('ANTHROPIC 与 anthropic', 'anthropic')
    const hits = segments.filter((s) => s.match)
    expect(hits.map((s) => s.text)).toEqual(['ANTHROPIC', 'anthropic'])
  })

  it('多处命中都被标出', () => {
    const segments = highlightSegments('AI 时代，AI 工具', 'AI')
    expect(segments.filter((s) => s.match)).toHaveLength(2)
  })

  it('搜索词里的正则元字符按字面处理', () => {
    const segments = highlightSegments('价格 (含税) 100%', '(含税)')
    expect(segments.find((s) => s.match)?.text).toBe('(含税)')
  })

  it('拼回原文本不丢字符', () => {
    const text = '前缀 ABC 后缀 ABC 尾巴'
    expect(highlightSegments(text, 'ABC').map((s) => s.text).join('')).toBe(text)
  })

  it('命中次数上限之外的段落不再标记', () => {
    const text = 'x '.repeat(40)
    const segments = highlightSegments(text, 'x')
    expect(segments.filter((s) => s.match).length).toBeLessThanOrEqual(24)
  })
})

describe('excerptAround', () => {
  it('短文本不截断', () => {
    expect(excerptAround('短摘要', '摘要')).toBe('短摘要')
  })

  it('长文本以命中处为中心取窗口', () => {
    const text = `${'铺垫'.repeat(100)}关键词${'后续'.repeat(100)}`
    const out = excerptAround(text, '关键词', 80)
    expect(out).toContain('关键词')
    expect(out.length).toBeLessThanOrEqual(82)
    expect(out.startsWith('…')).toBe(true)
    expect(out.endsWith('…')).toBe(true)
  })

  it('未命中时原样返回', () => {
    const text = 'a'.repeat(300)
    expect(excerptAround(text, '找不到', 80)).toBe(text)
  })

  it('空查询原样返回', () => {
    const text = 'a'.repeat(300)
    expect(excerptAround(text, '', 80)).toBe(text)
  })
})
