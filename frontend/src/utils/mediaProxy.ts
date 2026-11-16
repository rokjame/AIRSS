/**
 * 图片代理改写。
 *
 * 很多源站做了防盗链，浏览器直连会 403，正文里就只剩碎图标。开关打开后
 * 把所有 `<img src>` 换成本站的 `/api/media/proxy`，由服务端抓一次并落盘。
 *
 * 只处理 http/https 的绝对地址：相对地址在抓取阶段已经绝对化过，
 * data: 内联图不需要代理，blob: 是本地临时对象更不能改。
 */
import { api } from '@/api'

const PROXY_ENDPOINT = '/api/media/proxy'

/**
 * 开关在服务端（管理员设置），前端只需知道自己该不该改写。
 *
 * 缓存一个 Promise 而不是布尔值：阅读器可能在开关返回前就渲染了正文，
 * 用 Promise 能让同一时刻的所有调用共享一次请求，而不是各发一次。
 * 失败按关闭处理——直连源站顶多看见几张破图，比整页渲染不出来好。
 */
let enabledPromise: Promise<boolean> | null = null

export function mediaCacheEnabled(): Promise<boolean> {
  if (enabledPromise === null) {
    enabledPromise = api
      .mediaConfig()
      .then((config) => config.enabled)
      .catch(() => false)
  }
  return enabledPromise
}

/** 设置变更后调用，让下次读取重新拉一次开关。 */
export function resetMediaCacheFlag(): void {
  enabledPromise = null
}

export function proxiedUrl(src: string, referer?: string): string {
  if (!src) return src
  if (!/^https?:\/\//i.test(src)) return src
  const params = new URLSearchParams({ url: src })
  if (referer) params.set('referer', referer)
  return `${PROXY_ENDPOINT}?${params.toString()}`
}

/**
 * 改写 HTML 里所有 img 的 src（含懒加载属性留下的 src）。
 *
 * 用 DOMParser 而不是正则：属性引号、大小写、`srcset` 这些细节用正则
 * 处理总有漏网，而这里输入是抓取阶段清洗过的 HTML，解析成本可接受。
 * 在没有 DOM 的环境（单元测试的 node preset）下退化为原样返回。
 */
export function proxyImagesInHtml(html: string, referer?: string): string {
  if (!html) return html
  if (typeof DOMParser === 'undefined') return html

  const doc = new DOMParser().parseFromString(html, 'text/html')
  let touched = false
  for (const img of Array.from(doc.querySelectorAll('img'))) {
    const src = img.getAttribute('src')
    if (src && /^https?:\/\//i.test(src)) {
      img.setAttribute('src', proxiedUrl(src, referer))
      touched = true
    }
    // srcset 里的每一段也要改，否则高 DPI 屏仍会直连源站
    const srcset = img.getAttribute('srcset')
    if (srcset) {
      const next = srcset
        .split(',')
        .map((part) => {
          const [url, ...rest] = part.trim().split(/\s+/)
          if (!url || !/^https?:\/\//i.test(url)) return part.trim()
          return [proxiedUrl(url, referer), ...rest].join(' ')
        })
        .join(', ')
      if (next !== srcset) {
        img.setAttribute('srcset', next)
        touched = true
      }
    }
  }
  return touched ? doc.body.innerHTML : html
}
