import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import SubscriptionsView from '../views/SubscriptionsView.vue'
import { useFeedStore } from '../stores/feed'

vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: vi.fn(),
  }),
}))

describe('SubscriptionsView 订阅源层级管理', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('按照分类进行层级聚合呈现，并支持未分类归集', async () => {
    const feedStore = useFeedStore()
    feedStore.subscriptions = [
      {
        feed_id: 1,
        feed: { id: 1, title: 'BBC Chinese', url: 'https://bbc.com/rss', failure_count: 0, listed: true },
        category: '技术/AI',
        unread_count: 3,
        custom_title: '',
        position: 0,
      },
      {
        feed_id: 2,
        feed: { id: 2, title: '少数派', url: 'https://sspai.com/feed', failure_count: 0, listed: true },
        category: '技术/AI',
        unread_count: 5,
        custom_title: '',
        position: 1,
      },
      {
        feed_id: 3,
        feed: { id: 3, title: '阮一峰的网络日志', url: 'https://ruanyifeng.com/atom.xml', failure_count: 0, listed: true },
        category: '读书',
        unread_count: 0,
        custom_title: '',
        position: 2,
      },
      {
        feed_id: 4,
        feed: { id: 4, title: '独立博客', url: 'https://example.com/rss', failure_count: 0, listed: true },
        category: '',
        unread_count: 2,
        custom_title: '',
        position: 3,
      },
    ] as any

    const wrapper = mount(SubscriptionsView)

    // 应展示各个分类层级标题栏
    const text = wrapper.text()
    expect(text).toContain('技术/AI')
    expect(text).toContain('读书')
    expect(text).toContain('未分类 / 默认分组')

    // 检查分类中源的数量统计
    expect(text).toContain('2 个源')
    expect(text).toContain('1 个源')

    // 检查分类总未读数统计
    expect(text).toContain('8 未读')
  })
})
