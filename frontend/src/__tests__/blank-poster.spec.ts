import { describe, expect, it } from 'vitest'

import {
  SOLID_RANGE,
  collapseBlankPosters,
  isBlank,
  probeImageRange,
} from '../utils/blankPoster'

/** 造一段和抽取器输出同构的正文：figure > a > img + figcaption。 */
function body(...caps: string[]): HTMLElement {
  const root = document.createElement('div')
  root.innerHTML = caps
    .map(
      (caption, i) =>
        `<figure><a href="https://t.me/x/${i}"><img src="https://cdn.example/p${i}.jpg" alt=""></a>` +
        `<figcaption>${caption}</figcaption></figure>`,
    )
    .join('')
  return root
}

describe('isBlank', () => {
  it('极差小于等于阈值才算纯色', () => {
    expect(isBlank(0)).toBe(true)
    expect(isBlank(SOLID_RANGE)).toBe(true)
    expect(isBlank(SOLID_RANGE + 1)).toBe(false)
  })

  it('没有量到数值时不当成纯色', () => {
    // 读不到像素（无 CORS、加载失败）必须原样保留封面，不能误删
    expect(isBlank(null)).toBe(false)
  })
})

describe('collapseBlankPosters', () => {
  it('把纯色封面折成一行文字链，文字用原图注', async () => {
    const root = body('视频 · 打开原帖播放')
    const collapsed = await collapseBlankPosters(root, async () => 3)

    expect(collapsed).toBe(1)
    expect(root.querySelector('img')).toBeNull()
    expect(root.querySelector('figcaption')).toBeNull()
    const link = root.querySelector('a')
    expect(link?.textContent).toBe('视频 · 打开原帖播放')
    expect(link?.getAttribute('href')).toBe('https://t.me/x/0')
    expect(root.querySelector('figure')?.classList.contains('cover-only')).toBe(true)
    expect(link?.classList.contains('cover-link')).toBe(true)
  })

  it('真封面一张都不动', async () => {
    const root = body('真封面')
    const collapsed = await collapseBlankPosters(root, async () => 216)

    expect(collapsed).toBe(0)
    expect(root.querySelectorAll('img')).toHaveLength(1)
    expect(root.querySelector('figcaption')?.textContent).toBe('真封面')
  })

  it('只收纯色那几张，其余照常显示', async () => {
    const root = body('纯色', '真封面')
    const collapsed = await collapseBlankPosters(root, async (src) =>
      src.endsWith('p0.jpg') ? 5 : 200,
    )

    expect(collapsed).toBe(1)
    expect(root.querySelectorAll('img')).toHaveLength(1)
    expect(root.querySelector('img')?.getAttribute('src')).toContain('p1.jpg')
  })

  it('图注为空时给一句兜底文案', async () => {
    const root = body('')
    await collapseBlankPosters(root, async () => 0)
    expect(root.querySelector('a')?.textContent).toBe('打开原帖')
  })

  it('量不到极差时按原样保留', async () => {
    const root = body('封面')
    const collapsed = await collapseBlankPosters(root, async () => null)
    expect(collapsed).toBe(0)
    expect(root.querySelectorAll('img')).toHaveLength(1)
  })
})

describe('probeImageRange', () => {
  it('没有 DOM 环境时返回 null 而不是抛错', async () => {
    const original = globalThis.Image
    // @ts-expect-error 故意抹掉构造器模拟非 DOM 环境
    delete globalThis.Image
    try {
      await expect(probeImageRange('https://cdn.example/a.jpg')).resolves.toBeNull()
    } finally {
      globalThis.Image = original
    }
  })

  it('图片加载失败时返回 null', async () => {
    class Failing {
      crossOrigin = ''
      onload: (() => void) | null = null
      onerror: (() => void) | null = null
      set src(_value: string) {
        queueMicrotask(() => this.onerror?.())
      }
    }
    const original = globalThis.Image
    // @ts-expect-error 只要 new 出来的对象有 onerror 就够了
    globalThis.Image = Failing
    try {
      await expect(probeImageRange('https://cdn.example/a.jpg')).resolves.toBeNull()
    } finally {
      globalThis.Image = original
    }
  })
})
