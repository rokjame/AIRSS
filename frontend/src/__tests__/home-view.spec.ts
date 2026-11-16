import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import HomeView from '../views/HomeView.vue'
import type { EventGroup, Article } from '../api'

const mockEvents: EventGroup[] = [
  {
    score: 0.88,
    articles: [
      {
        article_id: 101,
        title: '黄仁勋辞职风波始末',
        url: 'https://example.com/101',
        feed_id: 1,
        feed_title: 'BBC Chinese',
        published_at: new Date(Date.now() - 3600 * 1000).toISOString(),
      },
      {
        article_id: 102,
        title: '芯片巨头人事变动深度剖析',
        url: 'https://example.com/102',
        feed_id: 2,
        feed_title: '少数派',
        published_at: new Date(Date.now() - 7200 * 1000).toISOString(),
      },
    ],
  },
]

function makeArticle(overrides: Partial<Article>): Article {
  return {
    id: 1,
    feed_id: 1,
    feed_title: '订阅源',
    title: '标题',
    url: 'https://example.com',
    author: '作者',
    published_at: new Date().toISOString(),
    published_exact: false,
    summary: '摘要内容',
    image_url: null,
    audio_url: null,
    is_read: false,
    is_favorite: false,
    is_read_later: false,
    is_hidden: false,
    ...overrides,
  }
}

const mockArticles: Article[] = [
  makeArticle({
    id: 201,
    feed_id: 3,
    feed_title: 'Live Science',
    title: 'Measles is back in the United States',
    url: 'https://example.com/201',
    author: 'Nicoletta Lanese',
    published_at: new Date(Date.now() - 10000 * 1000).toISOString(),
    summary: 'The Pan American Health Organization has issued an epidemiological alert...',
    image_url: 'https://example.com/image.jpg',
  }),
  makeArticle({
    id: 202,
    feed_id: 4,
    feed_title: '少数派',
    title: '怀旧手记 | 索尼 CLIÉ 千禧年 Palm OS PDA 深度回忆',
    url: 'https://example.com/202',
    author: '随便好啦',
    published_at: new Date(Date.now() - 86400 * 1000 * 4).toISOString(), // 4天前
    summary: 'Matrix 首页推荐，关于工业设计与 PalmOS 辉煌年代的回忆...',
    is_read: true,
    is_favorite: true,
  }),
]

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/home', name: 'home', component: HomeView },
      { path: '/unread', name: 'unread', component: { template: '<div data-testid="unread-page" />' } },
      { path: '/a/:id', name: 'article', component: { template: '<div data-testid="article-page" />' } },
    ],
  })
}

describe('HomeView 智能聚合主页与瀑布流卡片系统', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
        if (url.includes('/api/search/events')) {
          return new Response(JSON.stringify({ enabled: true, groups: mockEvents }), { status: 200 })
        }
        if (url.includes('/api/articles')) {
          return new Response(JSON.stringify({ total: 2, articles: mockArticles }), { status: 200 })
        }
        if (url.includes('/api/subscriptions')) {
          return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )
  })

  it('成功渲染主页顶部控制台并呈现聚合事件卡片与精选长文卡片', async () => {
    const router = makeRouter()
    await router.push('/home')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="home-view"]').exists()).toBe(true)
    // 渲染了按日期分割的区块
    expect(wrapper.find('[data-testid="home-date-section"]').exists()).toBe(true)
    // 渲染了每日专属智能简报卡片
    expect(wrapper.find('[data-testid="home-briefing-card"]').exists()).toBe(true)
    // 渲染了分类专栏区块
    expect(wrapper.find('[data-testid="home-category-section"]').exists()).toBe(true)

    // 渲染了事件卡片
    const eventCards = wrapper.findAll('[data-testid="home-event-card"]')
    expect(eventCards.length).toBeGreaterThanOrEqual(1)
    expect(eventCards[0]!.text()).toContain('黄仁勋辞职风波始末')
    expect(eventCards[0]!.text()).toContain('多源热点聚类')
    expect(eventCards[0]!.text()).toContain('2 家信源')

    // 渲染了长文速览卡片
    const digestCards = wrapper.findAll('[data-testid="home-digest-card"]')
    expect(digestCards.length).toBeGreaterThanOrEqual(1)
    expect(digestCards[0]!.text()).toContain('Measles is back')
  })

  it('HomeHeader 严格保证 h-14 基准线高度且按钮圆润微立体', async () => {
    const router = makeRouter()
    await router.push('/home')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    const header = wrapper.find('header')
    expect(header.exists()).toBe(true)
    // 严格锁定全站基准高度 56px (h-14) 与底部分割线
    expect(header.classes()).toContain('h-14')
    expect(header.classes()).toContain('border-b')

    // 检查刷新按钮具备 rounded-xl 与 h-8 规范，且移除了无用的三栏阅读按钮
    const refreshBtn = wrapper.find('[data-testid="home-refresh"]')
    expect(refreshBtn.classes()).toContain('rounded-xl')
    expect(refreshBtn.classes()).toContain('h-8')

    expect(wrapper.find('[data-testid="home-switch-reader"]').exists()).toBe(false)
  })

  it('AI 未配置时不捏造假摘要，清晰提示“AI 简报服务暂不可用”并引导配置', async () => {
    const router = makeRouter()
    await router.push('/home')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    const briefingCard = wrapper.find('[data-testid="home-briefing-card"]')
    expect(briefingCard.exists()).toBe(true)

    // 严禁将原始文章截取伪装成 AI 简报
    expect(briefingCard.text()).not.toContain('本日焦点要闻 TL;DR 速览')
    expect(briefingCard.text()).toContain('AI 简报服务暂不可用')
    expect(briefingCard.text()).toContain('前往配置网关')
  })

  it('信源徽标与事件微标签具备 whitespace-nowrap 绝不发生折行挤压', async () => {
    const router = makeRouter()
    await router.push('/home')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    // 检查 HomeEventCard 中的来源微标签
    const eventCard = wrapper.find('[data-testid="home-event-card"]')
    const eventBadges = eventCard.findAll('span.rounded-md')
    expect(eventBadges.length).toBeGreaterThanOrEqual(1)
    for (const b of eventBadges) {
      expect(b.classes()).toContain('whitespace-nowrap')
    }

    // 检查 HomeDigestCard 中的来源标签
    const digestCard = wrapper.find('[data-testid="home-digest-card"]')
    const feedSpan = digestCard.find('span.rounded-full')
    expect(feedSpan.classes()).toContain('whitespace-nowrap')
  })

  it('点击事件卡片与长文卡片能直接导航至正文阅读路由', async () => {
    const router = makeRouter()
    await router.push('/home')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    const digestCard = wrapper.find('[data-testid="home-digest-card"]')
    await digestCard.trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/a/201')
  })

  it('支持切换时间范围筛选并呈现对应跨度资讯', async () => {
    const router = makeRouter()
    await router.push('/home')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router],
      },
    })
    await flushPromises()

    // 默认是 3d，4天前的文章被滤掉，仅展示 1 篇
    expect(wrapper.findAll('[data-testid="home-digest-card"]').length).toBe(1)

    // 切换至“全部时间”
    const allRangeBtn = wrapper.find('[data-testid="range-all"]')
    expect(allRangeBtn.exists()).toBe(true)
    await allRangeBtn.trigger('click')
    await flushPromises()

    // 现在 201 和 202 均符合条件
    expect(wrapper.findAll('[data-testid="home-digest-card"]').length).toBe(2)
  })
})
