/**
 * 纯色封面折叠。
 *
 * Telegram 有些视频帖本身没有封面帧，服务端给的是 320×320 的纯色占位图
 * （实测 1030 字节的一张全黑图）。正文里留一块这么大的黑方块毫无信息量，
 * 只剩视觉噪音——但那个位置确实对应一个视频，所以折成一行可点的文字。
 *
 * 判据用 RGB 通道极差而不是「主色占比」：JPEG 有压缩噪点，纯色图的颜色也
 * 不会只有一种，但整张图的取值范围一定极窄。实测 16×16 采样下纯色占位
 * 极差 8、真封面普遍 200 以上，40 这条线两边都很空。
 */

/** 只有 figure 里被链接包住的图才折叠——折叠后还得留得下一行文字链。 */
const CANDIDATE = 'figure > a > img'

/** 缩到 16×16 采样。再小会把真封面里的细节平均掉，再大只是白费像素。 */
const PROBE_SIZE = 16

/** 极差不超过这个值就当成纯色。 */
export const SOLID_RANGE = 40

export function isBlank(range: number | null): boolean {
  return range !== null && range <= SOLID_RANGE
}

/**
 * 量一张图在 16×16 下的最大通道极差，读不到像素时返回 null。
 *
 * 必须新开一个带 crossOrigin 的 Image：页面上那个 img 没有这个属性，
 * 画进 canvas 会污染画布，getImageData 直接抛 SecurityError。源站不
 * 发 CORS 头时同样会失败——那种情况下宁可原样显示封面也不误删。
 */
export function probeImageRange(src: string): Promise<number | null> {
  return new Promise((resolve) => {
    if (typeof Image === 'undefined' || typeof document === 'undefined') {
      resolve(null)
      return
    }
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.onload = () => {
      try {
        const canvas = document.createElement('canvas')
        canvas.width = PROBE_SIZE
        canvas.height = PROBE_SIZE
        const ctx = canvas.getContext('2d')
        if (!ctx) {
          resolve(null)
          return
        }
        ctx.drawImage(img, 0, 0, PROBE_SIZE, PROBE_SIZE)
        const data = ctx.getImageData(0, 0, PROBE_SIZE, PROBE_SIZE).data
        let lowR = 255
        let lowG = 255
        let lowB = 255
        let highR = 0
        let highG = 0
        let highB = 0
        for (let i = 0; i < data.length; i += 4) {
          const r = data[i] ?? 0
          const g = data[i + 1] ?? 0
          const b = data[i + 2] ?? 0
          if (r < lowR) lowR = r
          if (g < lowG) lowG = g
          if (b < lowB) lowB = b
          if (r > highR) highR = r
          if (g > highG) highG = g
          if (b > highB) highB = b
        }
        resolve(Math.max(highR - lowR, highG - lowG, highB - lowB))
      } catch {
        resolve(null)
      }
    }
    img.onerror = () => resolve(null)
    img.src = src
  })
}

/**
 * 把正文里纯色的封面图折成一行文字链，返回折叠了几处。
 *
 * 折叠后 figure 里只剩那个链接，文字沿用原本的图注（“视频 · 打开原帖播放”），
 * 所以读者仍知道这里有个视频、可以点进去看；图注本身被吸收进链接，不会重复。
 */
export async function collapseBlankPosters(
  root: HTMLElement,
  probe: (src: string) => Promise<number | null> = probeImageRange,
): Promise<number> {
  const covers = Array.from(root.querySelectorAll<HTMLImageElement>(CANDIDATE))
  if (covers.length === 0) return 0

  let collapsed = 0
  for (const img of covers) {
    const src = img.getAttribute('src')
    if (!src) continue
    const range = await probe(src)
    if (!isBlank(range)) continue

    const link = img.closest('a')
    const figure = img.closest('figure')
    if (!link || !figure) continue

    // 图注先取走再清空，否则删节点时连文字一起没了
    const caption = figure.querySelector('figcaption')
    const label = (caption?.textContent ?? '').trim() || '打开原帖'
    link.textContent = label
    link.classList.add('cover-link')
    img.remove()
    caption?.remove()
    figure.classList.add('cover-only')
    collapsed += 1
  }
  return collapsed
}
