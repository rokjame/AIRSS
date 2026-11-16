import { describe, expect, it } from 'vitest'
import {
  convertHtml,
  convertText,
  detectVariant,
  toSimplified,
  toTraditional,
} from '@/utils/chinese'

describe('简繁中文互转与 HTML 安全转换', () => {
  it('正确将简体中文转换为繁体中文', () => {
    const text = '当电池耗尽时，更换电池即可 —— 细胞如果能注入新鲜线粒体又会怎样？'
    const trad = toTraditional(text)
    expect(trad).toBe('當電池耗盡時，更換電池即可 —— 細胞如果能注入新鮮線粒體又會怎樣？')
  })

  it('正确将繁体中文转换为简体中文', () => {
    const text = '當電池耗盡時，更換電池即可 —— 細胞如果能注入新鮮線粒體又會怎樣？'
    const simp = toSimplified(text)
    expect(simp).toBe('当电池耗尽时，更换电池即可 —— 细胞如果能注入新鲜线粒体又会怎样？')
  })

  it('支持多种异体字与繁简一对多映射', () => {
    expect(toSimplified('醫生發現他身體裏的骨頭')).toBe('医生发现他身体里的骨头')
    expect(toSimplified('網絡與雲端計算')).toBe('网络与云端计算')
    expect(toTraditional('网络与云计算')).toBe('網絡與雲計算')
  })

  it('安全转换 HTML：严格保护标签名、属性、链接、实体编码不被篡改', () => {
    const html =
      '<div class="article-content" data-id="101"><p>当电池耗尽时，<a href="https://example.com/battery?test=1&a=2" target="_blank">更换电池</a> &amp; 保持联系。</p></div>'
    const converted = convertHtml(html, 'traditional')
    expect(converted).toBe(
      '<div class="article-content" data-id="101"><p>當電池耗盡時，<a href="https://example.com/battery?test=1&a=2" target="_blank">更換電池</a> &amp; 保持聯系。</p></div>',
    )
  })

  it('在 original 模式下原样返回字符串', () => {
    const text = '这是原始文本'
    expect(convertText(text, 'original')).toBe('这是原始文本')
    expect(convertHtml('<p>这是原始文本</p>', 'original')).toBe('<p>这是原始文本</p>')
  })

  it('边界输入安全处理（空字符串、null、undefined）', () => {
    expect(convertText('', 'traditional')).toBe('')
    expect(convertText(null, 'traditional')).toBe('')
    expect(convertText(undefined, 'traditional')).toBe('')
    expect(convertHtml('', 'simplified')).toBe('')
    expect(convertHtml(null, 'simplified')).toBe('')
  })

  it('保护 script/style 块与行内属性不被误转', () => {
    const raw = '<style>body { font-family: "Microsoft YaHei"; }</style><script>console.log("测试");</script><p title="测试">测试内容</p>'
    const converted = convertHtml(raw, 'traditional')
    expect(converted).toContain('<style>body { font-family: "Microsoft YaHei"; }</style>')
    expect(converted).toContain('<script>console.log("测试");</script>')
    expect(converted).toContain('<p title="测试">測試內容</p>')
  })

  it('智能检测文本的繁简特征', () => {
    expect(detectVariant('這是一篇繁體中文文章')).toBe('traditional')
    expect(detectVariant('这是一篇简体中文文章')).toBe('simplified')
    expect(detectVariant('Hello world 123')).toBe('unknown')
  })
})
