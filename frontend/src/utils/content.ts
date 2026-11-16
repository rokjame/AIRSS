import type { Article, ArticleContent } from '@/api'

/**
 * 剥除 HTML 标签，返回纯文本
 */
export function stripHtml(html: string): string {
  if (!html) return ''
  return html
    .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, '')
    .replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/\s+/g, ' ')
    .trim()
}

/**
 * 判断当前文章正文是否明显只是摘要或不全（例如仅包含简短 Excerpt 或包含 "...查看全文"）
 */
export function isLikelyExcerpt(content: ArticleContent | null | undefined, article: Article): boolean {
  if (!article.url) return false
  if (!content || !content.html) return true
  // 已成功从原网页抓取全文的不再认为是摘要
  if (content.source === 'fetch') return false
  // 后端已经把"订阅源只给了摘要"的情况明确标成 excerpt，直接采信
  if (content.source === 'excerpt') return true

  const text = (content.text || stripHtml(content.html)).trim()

  // 1. 明显的截断标记（如少数派等源常见的 "...查看全文"、"阅读全文"、"Read more" 等）
  const truncationPattern = /(?:查看全文|阅读全文|阅读更多|展开全文|继续阅读|Read\s*more|Continue\s*reading|Full\s*story|…查看全文|\.\.\.查看全文)/i
  if (truncationPattern.test(text) || truncationPattern.test(content.html)) {
    return true
  }

  // 2. 文本量极短（小于 260 字）且具备外部原文 URL，极可能是仅带摘要的 RSS 源
  if (text.length < 260) {
    return true
  }

  // 3. 内容与文章简短摘要高度重合（说明 RSS 没有给出 content:encoded，只给了 summary）
  if (article.summary) {
    const summaryClean = stripHtml(article.summary).trim()
    if (summaryClean.length > 0 && Math.abs(text.length - summaryClean.length) < 30) {
      if (text.startsWith(summaryClean.slice(0, 30)) || summaryClean.startsWith(text.slice(0, 30))) {
        return true
      }
    }
  }

  return false
}
