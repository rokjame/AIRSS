import { describe, expect, it } from 'vitest'

import { renderMarkdown } from '../utils/markdown'

describe('renderMarkdown', () => {
  it('转义原始 HTML 与危险协议链接，防止 XSS', () => {
    const html = renderMarkdown(
      '<script>alert(1)</script> [点我](javascript:alert(2)) [安全链接](https://example.com)',
    )
    expect(html).not.toContain('<script>')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).not.toContain('href="javascript:')
    expect(html).toContain('href="https://example.com"')
    expect(html).toContain('rel="noopener noreferrer"')
  })

  it('正确渲染标题、中文紧邻粗体、列表、引用与行内溯源角标', () => {
    const src = [
      '## 核心内容与结论',
      '',
      '**说明**：本文是一则简报[1]。',
      '',
      '- **政策背景**：加快构建体系[2]',
      '',
      '> 关键提示：关注后续细则',
    ].join('\n')

    const html = renderMarkdown(src, new Set([1, 2]))
    expect(html).toContain('<h2>核心内容与结论</h2>')
    expect(html).toContain('<strong>说明</strong>：本文是一则简报')
    expect(html).toContain('<li><strong>政策背景</strong>：加快构建体系')
    expect(html).toContain('<blockquote>')
    expect(html).toContain('data-cite-index="1"')
    expect(html).toContain('md-cite--active')
  })

  it('正确渲染 GFM 表格与对齐方式', () => {
    const src = [
      '| 指标 | 目标值 | 期限 |',
      '| :--- | :---: | ---: |',
      '| 入托率 | 17.5% | 2030年 |',
    ].join('\n')

    const html = renderMarkdown(src)
    expect(html).toContain('<table>')
    expect(html).toContain('<th align="left">指标</th>')
    expect(html).toContain('<th align="center">目标值</th>')
    expect(html).toContain('<td align="right">2030年</td>')
  })

  it('支持流式未闭合代码块与带复制按钮的完整代码块', () => {
    const streamingPartial = '```python\nprint("hello")'
    const partialHtml = renderMarkdown(streamingPartial)
    expect(partialHtml).toContain('md-code-block')
    expect(partialHtml).toContain('python')
    expect(partialHtml).toContain('data-copy-code="1"')
    expect(partialHtml).toContain('print(&quot;hello&quot;)')
  })
})
