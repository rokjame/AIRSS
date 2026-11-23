import { describe, expect, it } from 'vitest'

import type { Subscription } from '@/api'
import { buildSubscriptionTree } from '@/utils/category'
import {
  flattenTree,
  planMove,
  sameLayout,
  zoneAt,
  type DropTarget,
  type LayoutItem,
} from '@/utils/dragTree'

function makeSub(
  feedId: number,
  category: string,
  position = 0,
): Subscription {
  return {
    feed_id: feedId,
    category,
    position,
    custom_title: '',
    unread_count: 0,
    created_at: '2026-01-01T00:00:00Z',
    view_mode: '',
    feed: {
      id: feedId,
      url: `https://example.com/${feedId}.xml`,
      title: `源 ${feedId}`,
      image_url: '',
      site_url: '',
      failure_count: 0,
      last_error: '',
    },
  } as unknown as Subscription
}

/**
 * 三个分类：技术(1,2)、技术/AI(3)、读书(4)，另有两篇未分类(5,6)。
 *
 * position 取全局递增（和 _subscribe_sync 的 MAX(position)+1 一致）：
 * 分类顺序由「该分类下最靠前的源」推出，两个分类 position 撞车时只能按名字排，
 * 测不出「跟着源走」这件事。
 */
function sampleSubs(): Subscription[] {
  return [
    makeSub(1, '技术', 0),
    makeSub(2, '技术', 1),
    makeSub(3, '技术/AI', 2),
    makeSub(4, '读书', 3),
    makeSub(5, '', 4),
    makeSub(6, '', 5),
  ]
}

function layoutOf(subs: Subscription[]): LayoutItem[] {
  const { tree, uncategorized } = buildSubscriptionTree(subs, {})
  return flattenTree(tree, uncategorized)
}

/** 断言用：把布局压成 "feed@category" 便于肉眼看顺序 */
function brief(items: LayoutItem[]): string[] {
  return items.map((item) => `${item.feed_id}@${item.category}`)
}

describe('flattenTree', () => {
  it('先本分类直属源，再子分类，未分类排最后', () => {
    expect(brief(layoutOf(sampleSubs()))).toEqual([
      '1@技术',
      '2@技术',
      '3@技术/AI',
      '4@读书',
      '5@',
      '6@',
    ])
  })

  it('分类内按 position 排，不按 feed_id', () => {
    const subs = [makeSub(9, '技术', 1), makeSub(8, '技术', 0)]
    expect(brief(layoutOf(subs))).toEqual(['8@技术', '9@技术'])
  })

  it('空树得到空布局', () => {
    expect(flattenTree([], [])).toEqual([])
  })
})

describe('planMove：源', () => {
  const layout = (): LayoutItem[] => layoutOf(sampleSubs())

  it('拖到同分类另一个源之后，只换顺序', () => {
    const after = planMove(layout(), { kind: 'feed', feedId: 1 }, {
      kind: 'feed',
      feedId: 2,
      zone: 'after',
    })
    expect(after).not.toBeNull()
    expect(brief(after!)).toEqual([
      '2@技术',
      '1@技术',
      '3@技术/AI',
      '4@读书',
      '5@',
      '6@',
    ])
  })

  it('拖到另一个源的旁边就跟着它换分类', () => {
    const after = planMove(layout(), { kind: 'feed', feedId: 1 }, {
      kind: 'feed',
      feedId: 4,
      zone: 'before',
    })
    expect(brief(after!)).toEqual([
      '2@技术',
      '3@技术/AI',
      '1@读书',
      '4@读书',
      '5@',
      '6@',
    ])
  })

  it('拖进分类：排在直属源之后、子分类之前', () => {
    const after = planMove(layout(), { kind: 'feed', feedId: 4 }, {
      kind: 'category',
      path: '技术',
      zone: 'inside',
    })
    expect(brief(after!)).toEqual([
      '1@技术',
      '2@技术',
      '4@技术',
      '3@技术/AI',
      '5@',
      '6@',
    ])
  })

  it('拖进未分类：category 清空并落到末尾', () => {
    const after = planMove(layout(), { kind: 'feed', feedId: 4 }, {
      kind: 'category',
      path: '',
      zone: 'inside',
    })
    expect(brief(after!)).toEqual([
      '1@技术',
      '2@技术',
      '3@技术/AI',
      '5@',
      '6@',
      '4@',
    ])
  })

  it('拖到自己身上无效', () => {
    expect(
      planMove(layout(), { kind: 'feed', feedId: 1 }, { kind: 'feed', feedId: 1, zone: 'after' }),
    ).toBeNull()
  })

  it('拖进一个不存在的分类无效', () => {
    expect(
      planMove(layout(), { kind: 'feed', feedId: 1 }, {
        kind: 'category',
        path: '不存在',
        zone: 'inside',
      }),
    ).toBeNull()
  })
})

describe('planMove：分类', () => {
  const layout = (): LayoutItem[] => layoutOf(sampleSubs())
  const target = (path: string, zone: DropTarget['zone']): DropTarget =>
    ({ kind: 'category', path, zone }) as DropTarget

  it('整个分类拖到另一个分类里面，路径跟着加前缀', () => {
    const after = planMove(layout(), { kind: 'category', path: '技术' }, target('读书', 'inside'))
    expect(brief(after!)).toEqual([
      '4@读书',
      '1@读书/技术',
      '2@读书/技术',
      '3@读书/技术/AI',
      '5@',
      '6@',
    ])
  })

  it('拖到同级分类之后，保持原来的父级', () => {
    const after = planMove(layout(), { kind: 'category', path: '技术' }, target('读书', 'after'))
    expect(brief(after!)).toEqual([
      '4@读书',
      '1@技术',
      '2@技术',
      '3@技术/AI',
      '5@',
      '6@',
    ])
  })

  it('拖到自己的子分类上无效（会把整段搬进自己内部）', () => {
    expect(
      planMove(layout(), { kind: 'category', path: '技术' }, target('技术/AI', 'inside')),
    ).toBeNull()
  })

  it('拖到自己身上无效', () => {
    expect(planMove(layout(), { kind: 'category', path: '技术' }, target('技术', 'before'))).toBeNull()
  })

  it('合并到同名分类被判为无效，避免两批源混在一起', () => {
    const subs = [makeSub(1, '技术', 0), makeSub(2, '工具/技术', 0)]
    const before = layoutOf(subs)
    expect(
      planMove(before, { kind: 'category', path: '技术' }, target('工具', 'inside')),
    ).toBeNull()
  })

  it('下沉后超过 5 级无效', () => {
    const subs = [makeSub(1, 'a', 0), makeSub(2, 'b/c/d/e/f', 1)]
    const before = layoutOf(subs)
    expect(planMove(before, { kind: 'category', path: 'a' }, target('b/c/d/e/f', 'inside'))).toBeNull()
  })

  it('恰好在第 5 级落位是允许的', () => {
    const subs = [makeSub(1, 'a', 0), makeSub(2, 'b/c/d/e', 1)]
    const before = layoutOf(subs)
    const after = planMove(before, { kind: 'category', path: 'a' }, target('b/c/d/e', 'inside'))
    expect(after).not.toBeNull()
    expect(brief(after!)).toContain('1@b/c/d/e/a')
  })

  it('把分类拖到源的旁边无效（语义不明确）', () => {
    expect(
      planMove(layout(), { kind: 'category', path: '技术' }, { kind: 'feed', feedId: 4, zone: 'before' }),
    ).toBeNull()
  })
})

describe('sameLayout', () => {
  it('顺序与归属完全一致时为真', () => {
    const a: LayoutItem[] = [
      { feed_id: 1, category: '技术' },
      { feed_id: 2, category: '' },
    ]
    expect(sameLayout(a, [...a])).toBe(true)
  })

  it('互换顺序即为假', () => {
    const a: LayoutItem[] = [
      { feed_id: 1, category: '技术' },
      { feed_id: 2, category: '技术' },
    ]
    const b: LayoutItem[] = [
      { feed_id: 2, category: '技术' },
      { feed_id: 1, category: '技术' },
    ]
    expect(sameLayout(a, b)).toBe(false)
  })

  it('只有归属变化也算变了', () => {
    const a: LayoutItem[] = [{ feed_id: 1, category: '技术' }]
    const b: LayoutItem[] = [{ feed_id: 1, category: '读书' }]
    expect(sameLayout(a, b)).toBe(false)
  })

  it('长度不同即为假', () => {
    expect(sameLayout([], [{ feed_id: 1, category: '' }])).toBe(false)
  })
})

describe('zoneAt', () => {
  function fakeEvent(clientY: number): DragEvent {
    return { clientY } as DragEvent
  }
  function fakeElement(top: number, height: number): HTMLElement {
    return { getBoundingClientRect: () => ({ top, height }) } as unknown as HTMLElement
  }

  it('分类行分三段', () => {
    const el = fakeElement(100, 100)
    expect(zoneAt(fakeEvent(105), el, true)).toBe('before')
    expect(zoneAt(fakeEvent(150), el, true)).toBe('inside')
    expect(zoneAt(fakeEvent(195), el, true)).toBe('after')
  })

  it('源行只有前后两段', () => {
    const el = fakeElement(100, 100)
    expect(zoneAt(fakeEvent(120), el, false)).toBe('before')
    expect(zoneAt(fakeEvent(180), el, false)).toBe('after')
  })

  it('高度为 0 时当作中段，不抛错', () => {
    expect(zoneAt(fakeEvent(0), fakeElement(0, 0), true)).toBe('inside')
  })
})
