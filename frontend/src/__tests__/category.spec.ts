import { describe, expect, it } from 'vitest'
import {
  splitCategoryPath,
  validateCategoryDepth,
  normalizeCategoryPath,
  buildCategoryTree,
  buildSubscriptionTree,
  MAX_CATEGORY_DEPTH,
} from '../utils/category'
import type { Subscription } from '../api'

describe('category utility', () => {
  it('正确解析斜杠和连字符分隔的分类路径', () => {
    expect(splitCategoryPath('技术/AI')).toEqual(['技术', 'AI'])
    expect(splitCategoryPath('技术-AI')).toEqual(['技术', 'AI'])
    expect(splitCategoryPath('科技/人工智能/大模型/应用')).toEqual(['科技', '人工智能', '大模型', '应用'])
    expect(splitCategoryPath('   技术 - AI - 算法  ')).toEqual(['技术', 'AI', '算法'])
    expect(splitCategoryPath('')).toEqual([])
  })

  it('严格限制最多 5 级层级分类', () => {
    expect(MAX_CATEGORY_DEPTH).toBe(5)

    // 5 级有效
    const res5 = validateCategoryDepth('一/二/三/四/五')
    expect(res5.valid).toBe(true)
    expect(res5.depth).toBe(5)

    // 6 级超标拦截
    const res6 = validateCategoryDepth('一/二/三/四/五/六')
    expect(res6.valid).toBe(false)
    expect(res6.depth).toBe(6)
    expect(res6.error).toContain('最多支持 5 级')

    // 连字符 6 级超标拦截
    const resHyphen6 = validateCategoryDepth('一-二-三-四-五-六')
    expect(resHyphen6.valid).toBe(false)
    expect(resHyphen6.depth).toBe(6)
  })

  it('规范化路径截取最多 5 级', () => {
    expect(normalizeCategoryPath('技术-AI')).toBe('技术/AI')
    expect(normalizeCategoryPath('A/B/C/D/E/F')).toBe('A/B/C/D/E')
  })

  it('构建多级树状结构，自动聚合父子层级数量', () => {
    const list = [
      { category: '技术/AI', count: 3 },
      { category: '技术/效率', count: 2 },
      { category: '技术-AI-大模型', count: 5 },
      { category: '读书', count: 4 },
    ]
    const tree = buildCategoryTree(list)
    expect(tree.length).toBe(2) // '技术' 和 '读书'

    const techNode = tree.find((n) => n.name === '技术')
    expect(techNode).toBeDefined()
    expect(techNode?.level).toBe(1)
    expect(techNode?.count).toBe(10) // 3 + 2 + 5
    expect(techNode?.children.length).toBe(2) // 'AI' 和 '效率'

    const aiNode = techNode?.children.find((n) => n.name === 'AI')
    expect(aiNode?.level).toBe(2)
    expect(aiNode?.count).toBe(8) // 3 + 5
    expect(aiNode?.children.length).toBe(1) // '大模型'
  })

  it('构建订阅源多级树结构并自动聚合未读与源数量', () => {
    const makeSub = (feed_id: number, category: string, unread_count: number, custom_title: string): Subscription =>
      ({
        feed_id,
        category,
        unread_count,
        custom_title,
        position: feed_id,
        created_at: new Date().toISOString(),
        feed: {
          id: feed_id,
          url: `https://example.com/${feed_id}.xml`,
          title: custom_title,
          description: '',
          link: '',
          image_url: null,
          source_type: 'rss',
          visibility: 'public',
          owner_id: null,
          listed: true,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
          fetched_at: null,
          error: null,
        },
      }) as unknown as Subscription

    const subs: Subscription[] = [
      makeSub(1, '技术/AI', 3, 'AI News'),
      makeSub(2, '技术/效率', 2, 'Sspai'),
      makeSub(3, '技术-AI-Agent', 5, 'Agent Daily'),
      makeSub(4, '读书', 1, 'Books'),
      makeSub(5, '', 4, 'Random Feed'),
    ]

    const { tree, uncategorized } = buildSubscriptionTree(subs)

    expect(uncategorized.length).toBe(1)
    expect(uncategorized[0]?.feed_id).toBe(5)

    expect(tree.length).toBe(2)
    const tech = tree.find((t) => t.name === '技术')
    expect(tech).toBeDefined()
    expect(tech?.unreadCount).toBe(10) // 3 + 2 + 5
    expect(tech?.feedCount).toBe(3)
    expect(tech?.children.length).toBe(2) // AI, 效率
  })

  it('分类顺序跟随最靠前的源，而不是按名字重排', () => {
    const makeSub = (feed_id: number, category: string, position: number): Subscription =>
      ({
        feed_id,
        category,
        position,
        unread_count: 0,
        custom_title: null,
        created_at: '2026-01-01T00:00:00.000000Z',
        view_mode: '',
        feed: { id: feed_id, url: `https://example.com/${feed_id}`, title: `源${feed_id}` },
      }) as unknown as Subscription

    // 「读书」的源整体排在前面，「技术」在后：即使「技术」名字排序更靠前，
    // 树上也应该把「读书」放上面——用户挪动源时期待分类跟着动。
    const subs: Subscription[] = [
      makeSub(1, '读书', 0),
      makeSub(2, '读书/小说', 1),
      makeSub(3, '技术/AI', 2),
      makeSub(4, '技术/效率', 3),
    ]

    const { tree } = buildSubscriptionTree(subs)
    expect(tree.map((n) => n.name)).toEqual(['读书', '技术'])
    expect(tree[1]?.children.map((n) => n.name)).toEqual(['AI', '效率'])
  })

  it('同分类下的源按 position 排，未分类源也按 position 排', () => {
    const makeSub = (feed_id: number, position: number, category = '技术'): Subscription =>
      ({
        feed_id,
        category,
        position,
        unread_count: 0,
        custom_title: null,
        created_at: '2026-01-01T00:00:00.000000Z',
        view_mode: '',
        feed: { id: feed_id, url: `https://example.com/${feed_id}`, title: `源${feed_id}` },
      }) as unknown as Subscription

    // 接口返回的是「按分类名分组」的数组，跟 position 无关；树要按 position 重排。
    const { tree, uncategorized } = buildSubscriptionTree([
      makeSub(9, 4),
      makeSub(7, 2),
      makeSub(8, 3),
      makeSub(30, 1, ''),
      makeSub(31, 0, ''),
    ])

    expect(tree[0]?.subs.map((s) => s.feed_id)).toEqual([7, 8, 9])
    expect(uncategorized.map((s) => s.feed_id)).toEqual([31, 30])
  })
})
