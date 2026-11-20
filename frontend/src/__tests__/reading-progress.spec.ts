import { beforeEach, describe, expect, it } from 'vitest'

import { readProgress, saveProgress } from '../utils/readingProgress'

const KEY = 'airss.reading.progress.v1'

describe('阅读位置记忆', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('没记过的文章返回 null', () => {
    expect(readProgress(42)).toBeNull()
  })

  it('记下的比例按千分位取整存起来', () => {
    saveProgress(7, 0.4321)
    expect(readProgress(7)).toBeCloseTo(0.432, 5)
    const raw = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    expect(raw['7'].ratio).toBe(0.432)
  })

  it('还在开头的不记，已经从文末返回的也不记', () => {
    saveProgress(1, 0.001)
    expect(readProgress(1)).toBeNull()
    saveProgress(2, 0.999)
    expect(readProgress(2)).toBeNull()
  })

  it('读到文末会把旧记录删掉，下次从头开始', () => {
    saveProgress(3, 0.5)
    expect(readProgress(3)).toBeCloseTo(0.5, 3)
    saveProgress(3, 1)
    expect(readProgress(3)).toBeNull()
    expect(localStorage.getItem(KEY)).not.toContain('"3"')
  })

  it('回到开头同样删掉旧记录', () => {
    saveProgress(4, 0.5)
    saveProgress(4, 0)
    expect(readProgress(4)).toBeNull()
  })

  it('存的是比例不是像素，同一个比例在不同高度下都能读回', () => {
    saveProgress(5, 0.25)
    expect(readProgress(5)).toBeCloseTo(0.25, 3)
  })

  it('坏数据不影响读取，直接当没记过', () => {
    localStorage.setItem(KEY, '{"6":{"ratio":"half","at":1}}')
    expect(readProgress(6)).toBeNull()
    localStorage.setItem(KEY, 'not json')
    expect(readProgress(6)).toBeNull()
    localStorage.setItem(KEY, '[]')
    expect(readProgress(6)).toBeNull()
  })

  it('超出上限时淘汰最久没读的那篇', () => {
    for (let id = 1; id <= 301; id += 1) saveProgress(id, 0.5)
    const raw = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    expect(Object.keys(raw)).toHaveLength(300)
    expect(raw['1']).toBeUndefined()
    expect(raw['301']).toBeDefined()
  })
})
