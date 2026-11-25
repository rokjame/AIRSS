import { describe, expect, it } from 'vitest'

import { buildCustomFontStack, FONT_CHECK_LIST } from '@/utils/font'
import { BOLD_MARKER_ATTR, isElementBold, syncBoldExemptions } from '@/utils/fontRender'

describe('字体渲染与动态粗体豁免核心', () => {
  it('buildCustomFontStack 自动补全中英文与 PostScript 别名且回退对齐', () => {
    const yahei = buildCustomFontStack('微软雅黑')
    expect(yahei).toContain('Microsoft YaHei UI')
    expect(yahei).toContain('MicrosoftYaHeiUI')
    expect(yahei).toContain('微软雅黑')

    const sarasa = buildCustomFontStack('更纱黑体 SC')
    expect(sarasa).toContain('Sarasa Gothic SC')
    expect(sarasa).toContain('Sarasa-Gothic-SC-Regular')

    expect(FONT_CHECK_LIST.length).toBeGreaterThan(15)
  })

  it('syncBoldExemptions 准确标记字重 ≥600 与可变字体粗体并忽略代码节点', () => {
    const root = document.createElement('div')
    root.innerHTML = `
      <p id="p-normal" style="font-weight: 400">普通正文</p>
      <p id="p-semi" style="font-weight: 600">半粗正文</p>
      <span id="s-bold" style="font-weight: bold">行内加粗</span>
      <span id="s-wght" style="font-variation-settings: 'wght' 700">可变字重</span>
      <pre><code id="c-bold" style="font-weight: 700">const x = 1</code></pre>
      <div id="empty-wrap"><span id="inner" style="font-weight: 700">内部文字</span></div>
    `
    document.body.appendChild(root)

    try {
      syncBoldExemptions(root)

      expect(root.querySelector('#p-normal')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(false)
      expect(root.querySelector('#p-semi')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(true)
      expect(root.querySelector('#s-bold')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(true)
      expect(root.querySelector('#s-wght')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(true)
      // 代码块不额外标记，直接由代码块豁免规则接管
      expect(root.querySelector('#c-bold')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(false)
      // 无直接文本节点的容器不误标记
      expect(root.querySelector('#empty-wrap')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(false)
      expect(root.querySelector('#inner')!.hasAttribute(BOLD_MARKER_ATTR)).toBe(true)

      // 字重回落到 400 后，重新扫描应移除粗体标记
      const semi = root.querySelector<HTMLElement>('#p-semi')!
      semi.style.fontWeight = '400'
      expect(isElementBold(semi)).toBe(false)
      syncBoldExemptions(root)
      expect(semi.hasAttribute(BOLD_MARKER_ATTR)).toBe(false)
    } finally {
      root.remove()
    }
  })
})
