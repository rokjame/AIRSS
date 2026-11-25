/**
 * 正文渲染辅助引擎（移植自 F9y4ng《字体渲染（自用脚本）》416688 `UltimateBoldProcessor`）。
 *
 * 为何需要动态粗体扫描：
 * 仅靠静态的 `h1..h6, b, strong` 选择器会漏掉 `<th>`、`<dt>`、带 `font-weight: 600/700`
 * 内联/类名的元素以及可变字体 `"wght" >= 600` 的片段。这些原本已经较粗的字形若再叠加
 * 墨迹增浓，会产生笔画膨胀和锯齿糊团。这里按脚本同款的 `hasDirectTextChild` +
 * `fontWeight >= 600` 判定为其打上 `data-fr-bold` 标记，统一豁免增浓。
 */

export const BOLD_MARKER_ATTR = 'data-fr-bold'

const IGNORED_TAGS = new Set([
  'HEAD',
  'META',
  'SCRIPT',
  'STYLE',
  'NOSCRIPT',
  'IFRAME',
  'OBJECT',
  'SVG',
  'G',
  'PATH',
  'CANVAS',
  'VIDEO',
  'AUDIO',
  'BR',
  'IMG',
  'HR',
  'PRE',
  'CODE',
  'KBD',
  'SAMP',
  'MATH',
])

const NON_WHITESPACE = /\S/
const WGHT_REGEX = /"wght"\s+(\d+(?:\.\d+)?)/

function hasDirectTextChild(el: Element): boolean {
  let node = el.firstChild
  while (node) {
    if (node.nodeType === 3 && node.nodeValue && NON_WHITESPACE.test(node.nodeValue)) {
      return true
    }
    node = node.nextSibling
  }
  return false
}

function isFontWeightBold(weight: string | null | undefined): boolean {
  if (!weight) return false
  const trimmed = weight.trim().toLowerCase()
  if (trimmed === 'bold' || trimmed === 'bolder') return true
  const numeric = Number(trimmed)
  return Number.isFinite(numeric) && numeric >= 600
}

export function isElementBold(el: Element): boolean {
  if (!(el instanceof HTMLElement)) return false
  if (isFontWeightBold(el.style.fontWeight)) return true

  const view = el.ownerDocument?.defaultView ?? (typeof window !== 'undefined' ? window : null)
  if (!view || typeof view.getComputedStyle !== 'function') return false

  const computed = view.getComputedStyle(el)
  if (isFontWeightBold(computed.fontWeight)) return true

  const fvs = computed.fontVariationSettings
  if (fvs && fvs !== 'normal' && fvs.includes('"wght"')) {
    const match = WGHT_REGEX.exec(fvs)
    if (match && Number(match[1]) >= 600) return true
  }
  return false
}

/**
 * 扫描容器内的文本承载元素，为有效字重 ≥ 600 的节点同步 `data-fr-bold` 属性。
 */
export function syncBoldExemptions(root: HTMLElement | null): void {
  if (!root || typeof document === 'undefined') return
  const doc = root.ownerDocument || document

  const candidates: Element[] = []
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, {
    acceptNode(node) {
      const el = node as Element
      if (IGNORED_TAGS.has(el.tagName)) return NodeFilter.FILTER_REJECT
      return NodeFilter.FILTER_ACCEPT
    },
  })

  let current: Node | null = walker.currentNode
  while (current) {
    if (current instanceof Element && hasDirectTextChild(current)) {
      candidates.push(current)
    }
    current = walker.nextNode()
  }

  for (const el of candidates) {
    const bold = isElementBold(el)
    const marked = el.hasAttribute(BOLD_MARKER_ATTR)
    if (bold && !marked) {
      el.setAttribute(BOLD_MARKER_ATTR, '')
    } else if (!bold && marked) {
      el.removeAttribute(BOLD_MARKER_ATTR)
    }
  }
}

/**
 * 监听正文容器内部 DOM 变更（如图片折叠、懒加载替换）并自动同步粗体豁免标记。
 * 忽略自身写入的 `data-fr-bold` 属性变更，防止触发观察死循环。
 */
export function observeBoldExemptions(root: HTMLElement): () => void {
  syncBoldExemptions(root)
  if (typeof MutationObserver === 'undefined') return () => undefined

  let timer: number | null = null
  const schedule = () => {
    if (timer !== null) return
    timer = window.setTimeout(() => {
      timer = null
      if (root.isConnected) syncBoldExemptions(root)
    }, 32)
  }

  const observer = new MutationObserver((mutations) => {
    for (const m of mutations) {
      if (m.type === 'attributes' && m.attributeName === BOLD_MARKER_ATTR) continue
      schedule()
      return
    }
  })

  observer.observe(root, { childList: true, subtree: true, attributes: true })
  return () => {
    if (timer !== null) window.clearTimeout(timer)
    observer.disconnect()
  }
}
