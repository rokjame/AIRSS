/**
 * 轻量、流式容错、XSS 安全的 Markdown 渲染器（CommonMark + GFM 子集）。
 *
 * 专为 AI 助手流式输出设计：
 * - 所有原始 HTML 字符在解析前统一转义，仅白名单链接协议（http/https/mailto）可点击。
 * - 未闭合的代码块在流式输出途中也能稳定成块渲染，不会闪烁。
 * - 支持标题、粗斜体、删除线、行内代码、围栏代码块（带复制按钮）、
 *   GFM 表格、引用块、有序/无序/任务列表，以及可点击的 [N] 溯源角标。
 */

const SAFE_URL_RE = /^(?:https?:\/\/|mailto:|\/|#)/i

export function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function sanitizeHref(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed || !SAFE_URL_RE.test(trimmed)) return null
  return escapeHtml(trimmed)
}

function renderTextWithCitations(escaped: string, citedIndices?: Set<number>): string {
  return escaped.replace(/\[(\d{1,3})\]/g, (_match, numStr: string) => {
    const idx = Number(numStr)
    const active = citedIndices ? citedIndices.has(idx) : false
    const cls = active ? 'md-cite md-cite--active' : 'md-cite'
    return `<button type="button" class="${cls}" data-cite-index="${idx}" title="定位引用 [${idx}]">${idx}</button>`
  })
}

function formatInlineSegment(raw: string, citedIndices?: Set<number>): string {
  // 先保护链接 [label](url)，避免 URL 里的下划线/星号被误解析
  const tokens: string[] = []
  const stash = (html: string): string => {
    const key = `\u0001L${tokens.length}\u0002`
    tokens.push(html)
    return key
  }

  let working = raw.replace(/\[([^\]]+)\]\(([^)\s]+(?:\s+"[^"]*")?)\)/g, (full, label: string, target: string) => {
    const urlPart = target.replace(/\s+"[^"]*"$/, '')
    const href = sanitizeHref(urlPart)
    if (!href) return escapeHtml(full)
    const renderedLabel = formatEmphasisAndCitations(label, citedIndices)
    return stash(`<a href="${href}" target="_blank" rel="noopener noreferrer">${renderedLabel}</a>`)
  })

  working = formatEmphasisAndCitations(working, citedIndices)
  return working.replace(/\u0001L(\d+)\u0002/g, (_m, idx: string) => tokens[Number(idx)] ?? '')
}

function formatEmphasisAndCitations(raw: string, citedIndices?: Set<number>): string {
  let html = escapeHtml(raw)
  html = html.replace(/\*\*\*([^\n*]+?)\*\*\*/g, '<strong><em>$1</em></strong>')
  html = html.replace(/\*\*([^\n]+?)\*\*/g, '<strong>$1</strong>')
  html = html.replace(/__([^\n_]+?)__/g, '<strong>$1</strong>')
  html = html.replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>')
  html = html.replace(/~~([^\n~]+?)~~/g, '<del>$1</del>')
  return renderTextWithCitations(html, citedIndices)
}

export function renderInline(raw: string, citedIndices?: Set<number>): string {
  if (!raw) return ''
  // 先拆分行内代码，防止代码里的 ** 或 [1] 被二次格式化
  const parts: string[] = []
  const codeRe = /(`+)([^`]*?)\1/g
  let last = 0
  let match: RegExpExecArray | null
  while ((match = codeRe.exec(raw)) !== null) {
    if (match.index > last) {
      parts.push(formatInlineSegment(raw.slice(last, match.index), citedIndices))
    }
    parts.push(`<code>${escapeHtml(match[2] ?? '')}</code>`)
    last = match.index + match[0].length
  }
  if (last < raw.length) {
    parts.push(formatInlineSegment(raw.slice(last), citedIndices))
  }
  return parts.join('')
}

function parseTableCells(line: string): string[] {
  let trimmed = line.trim()
  if (trimmed.startsWith('|')) trimmed = trimmed.slice(1)
  if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1)
  const cells: string[] = []
  let current = ''
  for (let i = 0; i < trimmed.length; i++) {
    const ch = trimmed[i]
    if (ch === '\\' && trimmed[i + 1] === '|') {
      current += '|'
      i += 1
      continue
    }
    if (ch === '|') {
      cells.push(current.trim())
      current = ''
      continue
    }
    current += ch
  }
  cells.push(current.trim())
  return cells
}

function parseTableAlignments(line: string): ('left' | 'center' | 'right')[] | null {
  const trimmed = line.trim()
  if (!trimmed.includes('|') && !trimmed.includes('-')) return null
  const cells = parseTableCells(trimmed)
  if (cells.length === 0) return null
  const aligns: ('left' | 'center' | 'right')[] = []
  for (const cell of cells) {
    if (!/^:?-{2,}:?$/.test(cell)) return null
    const left = cell.startsWith(':')
    const right = cell.endsWith(':')
    if (left && right) aligns.push('center')
    else if (right) aligns.push('right')
    else aligns.push('left')
  }
  return aligns
}

function isBlockStarter(line: string, nextLine?: string): boolean {
  const trimmed = line.trim()
  if (!trimmed) return true
  if (/^(?:```|~~~)/.test(trimmed)) return true
  if (/^#{1,6}\s+/.test(trimmed)) return true
  if (/^>\s?/.test(trimmed)) return true
  if (/^(?:\*{3,}|-{3,}|_{3,})\s*$/.test(trimmed)) return true
  if (/^\s*(?:[-*+]|\d+[.)])\s+/.test(line)) return true
  if (trimmed.includes('|') && nextLine && parseTableAlignments(nextLine) !== null) return true
  return false
}

export function renderMarkdown(source: string, citedIndices?: Set<number>): string {
  const normalized = source.replace(/\r\n?/g, '\n')
  if (!normalized.trim()) return ''

  const lines = normalized.split('\n')
  const out: string[] = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i] ?? ''
    const trimmed = line.trim()

    if (!trimmed) {
      i += 1
      continue
    }

    // 1. 围栏代码块（支持流式未闭合代码块）
    const fenceMatch = trimmed.match(/^(```+|~~~+)\s*([a-zA-Z0-9_+-]*)/)
    if (fenceMatch) {
      const fence = fenceMatch[1] ?? '```'
      const fenceChar = fence[0] ?? '`'
      const lang = fenceMatch[2] ?? ''
      const codeLines: string[] = []
      i += 1
      while (i < lines.length) {
        const inner = (lines[i] ?? '').trim()
        if (inner.startsWith(fenceChar.repeat(fence.length)) && /^[`~\s]*$/.test(inner)) {
          i += 1
          break
        }
        codeLines.push(lines[i] ?? '')
        i += 1
      }
      const codeText = codeLines.join('\n')
      const langBadge = lang ? `<span class="md-code-lang">${escapeHtml(lang)}</span>` : '<span class="md-code-lang">code</span>'
      out.push(
        `<div class="md-code-block"><div class="md-code-head">${langBadge}<button type="button" class="md-code-copy" data-copy-code="1">复制</button></div><pre><code>${escapeHtml(codeText)}</code></pre></div>`,
      )
      continue
    }

    // 2. 标题
    const headingMatch = trimmed.match(/^(#{1,6})\s+(.+?)\s*#*$/)
    if (headingMatch) {
      const level = headingMatch[1]!.length
      out.push(`<h${level}>${renderInline(headingMatch[2]!, citedIndices)}</h${level}>`)
      i += 1
      continue
    }

    // 3. 分隔线
    if (/^(?:\*{3,}|-{3,}|_{3,})\s*$/.test(trimmed)) {
      out.push('<hr />')
      i += 1
      continue
    }

    // 4. GFM 表格
    if (trimmed.includes('|') && i + 1 < lines.length) {
      const aligns = parseTableAlignments(lines[i + 1] ?? '')
      if (aligns !== null) {
        const headers = parseTableCells(line)
        const colCount = Math.max(headers.length, aligns.length)
        const ths = Array.from({ length: colCount }, (_, idx) => {
          const align = aligns[idx] ?? 'left'
          return `<th align="${align}">${renderInline(headers[idx] ?? '', citedIndices)}</th>`
        }).join('')
        i += 2
        const rowsHtml: string[] = []
        while (i < lines.length) {
          const rowLine = (lines[i] ?? '').trim()
          if (!rowLine || !rowLine.includes('|') || isBlockStarter(lines[i] ?? '', lines[i + 1])) break
          const cells = parseTableCells(lines[i] ?? '')
          const tds = Array.from({ length: colCount }, (_, idx) => {
            const align = aligns[idx] ?? 'left'
            return `<td align="${align}">${renderInline(cells[idx] ?? '', citedIndices)}</td>`
          }).join('')
          rowsHtml.push(`<tr>${tds}</tr>`)
          i += 1
        }
        const tbody = rowsHtml.length ? `<tbody>${rowsHtml.join('')}</tbody>` : ''
        out.push(`<div class="md-table-wrap"><table><thead><tr>${ths}</tr></thead>${tbody}</table></div>`)
        continue
      }
    }

    // 5. 引用块
    if (/^>\s?/.test(trimmed)) {
      const quoteLines: string[] = []
      while (i < lines.length && /^>\s?/.test((lines[i] ?? '').trim())) {
        quoteLines.push((lines[i] ?? '').trim().replace(/^>\s?/, ''))
        i += 1
      }
      out.push(`<blockquote>${renderMarkdown(quoteLines.join('\n'), citedIndices)}</blockquote>`)
      continue
    }

    // 6. 有序/无序列表（支持缩进子项与任务复选框）
    const listMatch = line.match(/^(\s*)(?:([-*+])|(\d+)[.)])\s+(.*)$/)
    if (listMatch) {
      const isOrdered = Boolean(listMatch[3])
      const tag = isOrdered ? 'ol' : 'ul'
      const itemsHtml: string[] = []

      while (i < lines.length) {
        const itemLine = lines[i] ?? ''
        const m = itemLine.match(/^(\s*)(?:([-*+])|(\d+)[.)])\s+(.*)$/)
        if (!m || Boolean(m[3]) !== isOrdered) break
        const baseIndent = m[1]!.length
        let itemText = m[4] ?? ''
        const subLines: string[] = []
        i += 1

        while (i < lines.length) {
          const cont = lines[i] ?? ''
          if (!cont.trim()) {
            // 空行后如果下一行仍是同列表项则结束本项
            if (i + 1 < lines.length && /^(\s*)(?:[-*+]|\d+[.)])\s+/.test(lines[i + 1] ?? '')) {
              break
            }
            subLines.push('')
            i += 1
            continue
          }
          const subMatch = cont.match(/^(\s*)(?:([-*+])|(\d+)[.)])\s+/)
          if (subMatch && subMatch[1]!.length <= baseIndent) break
          if (subMatch && subMatch[1]!.length > baseIndent) {
            subLines.push(cont.slice(baseIndent + 2))
            i += 1
            continue
          }
          if (!isBlockStarter(cont, lines[i + 1])) {
            itemText += `\n${cont.trim()}`
            i += 1
            continue
          }
          break
        }

        let checkbox = ''
        const taskMatch = itemText.match(/^\[([ xX])\]\s+(.*)$/s)
        if (taskMatch) {
          const checked = taskMatch[1]!.toLowerCase() === 'x'
          checkbox = `<input type="checkbox" disabled ${checked ? 'checked ' : ''}class="md-task-box" />`
          itemText = taskMatch[2] ?? ''
        }

        const inlineHtml = itemText
          .split('\n')
          .map((seg) => renderInline(seg, citedIndices))
          .join('<br />')
        const nestedHtml = subLines.some((l) => l.trim())
          ? renderMarkdown(subLines.join('\n'), citedIndices)
          : ''
        itemsHtml.push(`<li>${checkbox}${inlineHtml}${nestedHtml}</li>`)
      }

      out.push(`<${tag}>${itemsHtml.join('')}</${tag}>`)
      continue
    }

    // 7. 普通段落
    const paraLines: string[] = []
    while (i < lines.length) {
      const current = lines[i] ?? ''
      if (!current.trim()) break
      if (paraLines.length > 0 && isBlockStarter(current, lines[i + 1])) break
      paraLines.push(current.trimEnd())
      i += 1
    }
    const paraHtml = paraLines
      .map((seg) => renderInline(seg, citedIndices))
      .join('<br />')
    out.push(`<p>${paraHtml}</p>`)
  }

  return out.join('\n')
}
