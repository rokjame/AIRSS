import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ArticleList from '../components/ArticleList.vue'
import ArticleReader from '../components/ArticleReader.vue'
import ArticleToolbar from '../components/ArticleToolbar.vue'
import SidebarNav from '../components/SidebarNav.vue'
import ReadingView from '../views/ReadingView.vue'
import { useFeedStore } from '../stores/feed'
import { useSessionStore } from '../stores/session'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'
import type { Article } from '../api'

const Blank = { template: '<div data-testid="blank" />' }

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', redirect: '/unread' },
      { path: '/unread', name: 'unread', component: Blank },
      { path: '/subscriptions', name: 'subscriptions', component: Blank },
      { path: '/ai', name: 'ai', component: Blank },
      { path: '/settings', name: 'settings', component: Blank },
      { path: '/me', name: 'me', component: Blank },
    ],
  })
}

const mockArticle: Article = {
  id: 1,
  feed_id: 10,
  feed_title: 'BBC Chinese',
  title: '测试文章标题，这是一篇非常重要的头条新闻',
  url: 'https://example.com/1',
  author: '记者',
  published_at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(), // 2小时前
  published_exact: true,
  image_url: null,
  audio_url: null,
  summary: '这里是一段很长的摘要内容，需要优雅单行截断，坚决杜绝半字裁切的问题',
  is_read: false,
  is_favorite: false,
  is_read_later: false,
  is_hidden: false,
}

describe('ArticleList 卡片排版与空间利用率优化', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('时间格式紧凑不含断行空格，摘要为行数受控截断', () => {
    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-1"]')
    expect(card.text()).toContain('BBC Chinese')
    expect(card.text()).toContain('2小时前')
    // 确保时间不是带空格的 "2 小时前"
    expect(card.text()).not.toContain('2 小时前')

    const summary = card.find('p')
    expect(summary.exists()).toBe(true)
    expect(summary.classes()).toContain('line-clamp-2')
    expect(summary.text()).toContain('这里是一段很长的摘要内容')
  })

  it('桌面端与移动端快捷操作整齐排列于元数据行，且支持触控与悬停交互', () => {
    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-1"]')
    const hoverBar = card.find('[data-testid="article-actions"]')
    expect(hoverBar.exists()).toBe(true)
    expect(hoverBar.classes()).toContain('opacity-80')
  })

  it('移动端下操作按钮始终完全可见，支持触屏直接交互', () => {
    const ui = useUiStore()
    ui.viewportWidth = 600
    expect(ui.isMobile).toBe(true)

    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-1"]')
    const actionBar = card.find('[data-testid="article-actions"]')
    expect(actionBar.classes()).toContain('opacity-100')
    expect(actionBar.classes()).not.toContain('opacity-80')
  })

  it('摘要与标题完全重复时智能省略，杜绝无意义复读', () => {
    const duplicateArticle: Article = {
      ...mockArticle,
      id: 2,
      title: '黃仁勳曾告訴我，那些關於中國與國家安全的問題',
      summary: '黃仁勳曾告訴我，那些關於中國與國家安全的問題',
    }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [duplicateArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-2"]')
    expect(card.text()).toContain('黃仁勳曾告訴我')
    // 重复摘要不渲染 <p>
    const summary = card.find('p')
    expect(summary.exists()).toBe(false)
  })

  it('摘要包含 HTML 标签或前导重复标题时自动净化', () => {
    const htmlArticle: Article = {
      ...mockArticle,
      id: 3,
      title: '科技头条新闻',
      summary: '<p>科技头条新闻 - 详细解读核心要点与未来趋势</p>',
    }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [htmlArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-3"]')
    const summary = card.find('p')
    expect(summary.exists()).toBe(true)
    // 标签被过滤，前导标题被剔除
    expect(summary.text()).toBe('详细解读核心要点与未来趋势')
    expect(summary.text()).not.toContain('<p>')
  })

  it('未读与已读文章建立强对比视觉层级，且来源为彩色胶囊，摘要为轻量浅灰字阶', () => {
    const readArticle: Article = {
      ...mockArticle,
      id: 4,
      title: '已读文章标题',
      is_read: true,
    }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle, readArticle],
      },
    })

    // 1. 未读文章标题：纯黑加粗 (font-bold text-slate-900)
    const unreadCard = wrapper.get('[data-testid="article-row-1"]')
    const unreadTitle = unreadCard.find('h3')
    expect(unreadTitle.classes()).toContain('font-bold')
    expect(unreadTitle.classes()).toContain('text-slate-900')
    // 存在未读呼吸小圆点与左侧强调指示线 (具备实体宽度 w-1 与主色 bg-indigo-500，且不含原生 HTML title)
    const unreadDot = unreadCard.find('[data-testid="unread-dot"]')
    expect(unreadDot.exists()).toBe(true)
    expect(unreadDot.attributes('title')).toBeUndefined()
    const unreadAccent = unreadCard.find('.absolute.left-0.top-3')
    expect(unreadAccent.exists()).toBe(true)
    expect(unreadAccent.classes()).toContain('w-1')
    expect(unreadAccent.classes().some((c) => c.includes('primary-color'))).toBe(true)

    // 2. 已读文章标题：保持加粗厚重 (font-bold)，通过深灰 (text-slate-600) 区分状态
    const readCard = wrapper.get('[data-testid="article-row-4"]')
    const readTitle = readCard.find('h3')
    expect(readTitle.classes()).toContain('font-bold')
    expect(readTitle.classes()).toContain('text-slate-600')
    expect(readCard.find('[data-testid="unread-dot"]').exists()).toBe(false)
    expect(readCard.find('.absolute.left-0.top-3').exists()).toBe(false)

    // 3. 来源为现代彩色胶囊 Badge
    const badge = unreadCard.find('.rounded-full.truncate')
    expect(badge.classes()).toContain('font-semibold')
    expect(badge.classes()).toContain('border')

    // 4. 摘要为明显的浅灰小字阶 (text-xs text-slate-500)
    const summary = unreadCard.find('p')
    expect(summary.classes()).toContain('text-xs')
    expect(summary.classes()).toContain('text-slate-500')
  })

  it('采用自然流式卡片容器，具备 px-3.5 py-3 紧凑内边距与 space-y-3.5 间距', () => {
    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle],
      },
    })

    const list = wrapper.get('[data-testid="article-list"]')
    expect(list.classes()).toContain('space-y-3.5')

    const card = wrapper.get('[data-testid="article-row-1"]')
    expect(card.classes()).toContain('px-3.5')
    expect(card.classes()).toContain('py-3')
    expect(card.classes()).toContain('rounded-2xl')
  })

  it('当前激活打开的文章卡片具备浅色表面、主色微光边框与左侧 Accent 强调线', () => {
    const feeds = useFeedStore()
    feeds.openArticleId = 1
    const ui = useUiStore()
    ui.viewportWidth = 1440 // 桌面端

    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-1"]')
    expect(card.classes().some((c) => c.includes('primary-color'))).toBe(true)
    // 左侧 Accent 强调线
    const accentLine = card.find('.absolute.left-0.top-3.bottom-3.w-1')
    expect(accentLine.exists()).toBe(true)
    expect(accentLine.classes().some((c) => c.includes('primary-color'))).toBe(true)
  })

  it('HTML 实体正确解码且缺失 feed_title 时保底展示“订阅源”', () => {
    const entityArticle: Article = {
      ...mockArticle,
      id: 5,
      feed_title: '',
      title: '关于&quot;AI&quot;的技术进展',
      summary: '根据报道&nbsp;&amp;&nbsp;业内人士透露：&#39;首个&#39;落地应用已发布',
    }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [entityArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-5"]')
    // 保底订阅源名称
    const badge = card.find('.rounded-full.truncate')
    expect(badge.text()).toBe('订阅源')

    // 实体解码
    const summary = card.find('p')
    expect(summary.exists()).toBe(true)
    expect(summary.text()).toContain('根据报道 & 业内人士透露：\'首个\'落地应用已发布')
    expect(summary.text()).not.toContain('&nbsp;')
    expect(summary.text()).not.toContain('&amp;')
  })

  it('极端超长连续无空格 URL 标题具备 line-clamp-2 与 break-words 约束', () => {
    const longUrlArticle: Article = {
      ...mockArticle,
      id: 6,
      title: 'https://example.com/very/long/unbroken/path/that/has/no/spaces/whatsoever/and/keeps/going/and/going/until/it/reaches/two/hundred/characters/total/length/to/test/proper/wrapping/behavior/in/the/card/container/without/blowing/it/out',
    }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [longUrlArticle],
      },
    })

    const card = wrapper.get('[data-testid="article-row-6"]')
    const title = card.find('h3')
    expect(title.classes()).toContain('line-clamp-2')
    expect(title.classes()).toContain('break-words')
    expect(title.text()).toContain('https://example.com')
  })

  it('标题样式区分未读与已读状态：未读醒目加粗纯黑，已读保持适度对比度而非惨白过浅', () => {
    const unreadArticle: Article = { ...mockArticle, id: 101, is_read: false }
    const readArticle: Article = { ...mockArticle, id: 102, is_read: true }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [unreadArticle, readArticle],
      },
    })

    const unreadTitle = wrapper.get('[data-testid="article-row-101"]').find('h3')
    expect(unreadTitle.classes()).toContain('font-bold')
    expect(unreadTitle.classes()).toContain('text-slate-900')

    const readTitle = wrapper.get('[data-testid="article-row-102"]').find('h3')
    expect(readTitle.classes()).toContain('font-bold')
    expect(readTitle.classes()).toContain('text-slate-600')
    expect(readTitle.classes()).not.toContain('text-slate-500')
  })

  it('支持文章主图：存在 image_url 时展示右侧封面，加载失败时自动隐藏；且支持 referrerpolicy 保障防盗链与 summary 图片回退', async () => {
    const imageArticle: Article = {
      ...mockArticle,
      id: 201,
      image_url: 'https://images.example.com/cover.jpg',
    }
    const noImageArticle: Article = {
      ...mockArticle,
      id: 202,
      image_url: null,
      summary: '纯文本摘要无图片',
    }
    const summaryImageArticle: Article = {
      ...mockArticle,
      id: 203,
      image_url: null,
      summary: '<p>前导文字<img src="https://images.example.com/summary-fallback.png" alt="cover">后续正文</p>',
    }

    const wrapper = mount(ArticleList, {
      props: {
        articles: [imageArticle, noImageArticle, summaryImageArticle],
      },
    })

    // 1. 直接指定 image_url
    const cardWithImage = wrapper.get('[data-testid="article-row-201"]')
    const cover = cardWithImage.find('[data-testid="article-cover"]')
    expect(cover.exists()).toBe(true)
    const img = cover.find('img')
    expect(img.attributes('src')).toBe('https://images.example.com/cover.jpg')
    expect(img.attributes('loading')).toBe('lazy')
    expect(img.attributes('referrerpolicy')).toBe('strict-origin-when-cross-origin')

    // 2. 无图片
    const cardWithoutImage = wrapper.get('[data-testid="article-row-202"]')
    expect(cardWithoutImage.find('[data-testid="article-cover"]').exists()).toBe(false)

    // 3. image_url 为空但 summary 中含有 <img> 标签时自动回退提取
    const cardWithSummaryImage = wrapper.get('[data-testid="article-row-203"]')
    const fallbackCover = cardWithSummaryImage.find('[data-testid="article-cover"]')
    expect(fallbackCover.exists()).toBe(true)
    const fallbackImg = fallbackCover.find('img')
    expect(fallbackImg.attributes('src')).toBe('https://images.example.com/summary-fallback.png')
    expect(fallbackImg.attributes('referrerpolicy')).toBe('strict-origin-when-cross-origin')

    // 4. 触发图片加载失败事件后静默熔断隐藏
    await img.trigger('error')
    expect(cardWithImage.find('[data-testid="article-cover"]').exists()).toBe(false)
  })
})

describe('ReadingView 列表头部刷新按钮与AI按钮移除', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        if (url.includes('/api/changes')) {
          return new Response(JSON.stringify({ article_seq: 0, user_seq: 0, unread_total: 0 }), { status: 200 })
        }
        if (url.includes('/api/subscriptions')) {
          return new Response(
            JSON.stringify({
              subscriptions: [{ feed_id: 10, feed: { title: 'BBC' }, category: '', position: 0, custom_title: null, unread_count: 0, created_at: '' }],
              categories: [],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/refresh')) {
          return new Response(JSON.stringify({ ok: true, feed_id: 10, inserted: 3 }), { status: 200 })
        }
        return new Response(JSON.stringify({ articles: [mockArticle], next_cursor: null, has_more: false, page_size: 50 }), { status: 200 })
      }),
    )
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('列表头部包含刷新按钮，且移除了AI伴读按钮，高度紧凑', async () => {
    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [router] },
    })
    await flushPromises()

    // 存在刷新按钮
    const refreshBtn = wrapper.find('[data-testid="refresh-feeds"]')
    expect(refreshBtn.exists()).toBe(true)

    // 右上角操作区不含 AI 伴读按钮
    const header = wrapper.find('header')
    expect(header.text()).not.toContain('AI 伴读')

    // 标题行采用全站水平基线高度 h-14
    expect(header.find('.h-14').exists()).toBe(true)

    // 点击刷新按钮触发 refreshFeeds
    const feeds = useFeedStore()
    const refreshSpy = vi.spyOn(feeds, 'refreshFeeds')
    await refreshBtn.trigger('click')
    expect(refreshSpy).toHaveBeenCalled()
  })

  it('桌面端左侧栏折叠时列表头部不显示重复展开按钮，由侧边栏自身统一控制折叠与展开', async () => {
    const ui = useUiStore()
    ui.viewportWidth = 1440
    ui.leftCollapsed = true

    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [router] },
    })
    await flushPromises()

    // 桌面端列表中栏不展示重复的 toggle-left 按钮
    const toggleBtn = wrapper.find('[data-testid="toggle-left"]')
    expect(toggleBtn.exists()).toBe(false)
  })

  it('移动端下不论 leftCollapsed 状态如何，toggle-left 始终展示“打开导航”并打开抽屉', async () => {
    const ui = useUiStore()
    ui.viewportWidth = 600
    ui.leftCollapsed = true // 即使偏好里被置为 true，移动端应始终判定为打开移动抽屉

    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [router] },
    })
    await flushPromises()

    const toggleBtn = wrapper.find('[data-testid="toggle-left"]')
    expect(toggleBtn.exists()).toBe(true)
    expect(toggleBtn.attributes('aria-label')).toBe('打开导航')

    await toggleBtn.trigger('click')
    expect(ui.drawerOpen).toBe(true)
  })

  it('ReadingView 列表头部移除了冗余的简繁按钮，只保留一个精简小按钮在正文工具栏', async () => {
    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [router] },
    })
    await flushPromises()

    const toggleBtn = wrapper.find('[data-testid="list-toggle-chinese"]')
    expect(toggleBtn.exists()).toBe(false)
  })

  it('ReadingView 欢迎引导卡片移除 hover:-translate-y-* 动效，使用纯阴影与边框避免边缘悬停抖动', async () => {
    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(ReadingView, {
      props: { filter: 'unread' },
      global: { plugins: [router] },
    })
    await flushPromises()

    const welcomeCards = [
      wrapper.find('[data-testid="welcome-card-unread"]'),
      wrapper.find('[data-testid="welcome-card-assistant"]'),
      wrapper.find('[data-testid="welcome-card-subscriptions"]'),
    ]

    for (const card of welcomeCards) {
      expect(card.exists()).toBe(true)
      expect(card.classes()).not.toContain('hover:-translate-y-0.5')
      expect(card.classes()).not.toContain('hover:-translate-y-1')
      expect(card.classes()).toContain('hover:shadow-md')
    }
  })

  it('ArticleToolbar 具备精简的小尺寸简繁转换按钮，点击联动 store 并提示状态且不占过多空间', async () => {
    const settings = useSettingsStore()
    settings.chineseVariant = 'original'

    const wrapper = mount(ArticleToolbar, {
      props: {
        article: mockArticle,
        content: null,
      },
    })

    // 简繁转换已收进「更多」菜单：先展开再取按钮
    await wrapper.get('[data-testid="action-more"]').trigger('click')
    const toggleBtn = wrapper.find('[data-testid="action-chinese-toggle"]')
    expect(toggleBtn.exists()).toBe(true)
    expect(toggleBtn.text()).toContain('简/繁')

    // 点击 1 次转为繁体
    await toggleBtn.trigger('click')
    expect(settings.chineseVariant).toBe('traditional')
    // 点完菜单自动收起，重新展开读取最新状态
    await wrapper.get('[data-testid="action-more"]').trigger('click')
    expect(wrapper.get('[data-testid="action-chinese-toggle"]').text()).toContain('繁')

    // 点击 2 次转为简体
    await wrapper.get('[data-testid="action-chinese-toggle"]').trigger('click')
    expect(settings.chineseVariant).toBe('simplified')
    await wrapper.get('[data-testid="action-more"]').trigger('click')
    expect(wrapper.get('[data-testid="action-chinese-toggle"]').text()).toContain('简')

    // 点击 3 次恢复原文
    await wrapper.get('[data-testid="action-chinese-toggle"]').trigger('click')
    expect(settings.chineseVariant).toBe('original')
    await wrapper.get('[data-testid="action-more"]').trigger('click')
    expect(wrapper.get('[data-testid="action-chinese-toggle"]').text()).toContain('简/繁')
  })

  it('ArticleToolbar 具备提取原网页全文按钮，支持触发提取与状态反馈', async () => {
    const wrapper = mount(ArticleToolbar, {
      props: {
        article: mockArticle,
        content: {
          available: true,
          html: '<p>短摘要…查看全文</p>',
          text: '短摘要…查看全文',
          source: 'feed',
          fetched_at: '2026-01-01',
          error: null,
        },
        fetchingFullContent: false,
      },
    })

    await wrapper.get('[data-testid="action-more"]').trigger('click')
    const fetchBtn = wrapper.find('[data-testid="action-fetch-full"]')
    expect(fetchBtn.exists()).toBe(true)
    expect(fetchBtn.text()).toContain('提取全文')

    await fetchBtn.trigger('click')
    expect(wrapper.emitted('fetchFullContent')).toBeTruthy()
  })

  it('ArticleToolbar 当已成功提取全文时展示已提取状态', async () => {
    const wrapper = mount(ArticleToolbar, {
      props: {
        article: mockArticle,
        content: {
          available: true,
          html: '<p>抓取到的原网页全文长内容</p>',
          text: '抓取到的原网页全文长内容',
          source: 'fetch',
          fetched_at: '2026-01-01',
          error: null,
        },
      },
    })

    await wrapper.get('[data-testid="action-more"]').trigger('click')
    const fetchBtn = wrapper.find('[data-testid="action-fetch-full"]')
    expect(fetchBtn.exists()).toBe(true)
    expect(fetchBtn.text()).toContain('重新提取全文')
    expect(fetchBtn.text()).toContain('已就绪')
  })

  it('ArticleToolbar 顶栏仅展示作者而不展示来源胶囊，无作者时优雅留空', async () => {
    // 1. 有作者时展示作者，不展示来源胶囊（在中栏和正文顶部已有呈现）
    const wrapper = mount(ArticleToolbar, {
      props: {
        article: mockArticle, // author: '记者', feed_title: 'BBC Chinese'
        content: null,
      },
    })
    expect(wrapper.text()).toContain('记者')
    expect(wrapper.text()).not.toContain('BBC Chinese')

    // 2. 无作者或纯空格时优雅留空，不展示任何冗余占位
    const noAuthorWrapper = mount(ArticleToolbar, {
      props: {
        article: { ...mockArticle, author: '' },
        content: null,
      },
    })
    expect(noAuthorWrapper.text()).not.toContain('BBC Chinese')
    expect(noAuthorWrapper.text()).not.toContain('记者')

    const whitespaceAuthorWrapper = mount(ArticleToolbar, {
      props: {
        article: { ...mockArticle, author: '   ' },
        content: null,
      },
    })
    expect(whitespaceAuthorWrapper.text()).not.toContain('BBC Chinese')
    expect(whitespaceAuthorWrapper.text()).not.toContain('作者')
  })

  it('ArticleList 卡片移除了 hover:-translate-y-* 动效，使用纯阴影与边框避免边缘光标抖动', async () => {
    const wrapper = mount(ArticleList, {
      props: {
        articles: [mockArticle],
      },
    })
    const card = wrapper.get('[data-testid="article-row-1"]')
    expect(card.classes()).not.toContain('hover:-translate-y-0.5')
    expect(card.classes()).not.toContain('hover:-translate-y-1')
    expect(card.classes()).toContain('hover:shadow-md')
  })

  it('ArticleReader 对 RSS 截断摘要展示一键提取全文卡片并可点击触发', async () => {
    const wrapper = mount(ArticleReader, {
      props: {
        article: mockArticle,
        content: {
          available: true,
          html: '<p>本周新预告《银翼杀手2099》终极预告发布…查看全文</p>',
          text: '本周新预告《银翼杀手2099》终极预告发布…查看全文',
          source: 'feed',
          fetched_at: '2026-01-01',
          error: null,
        },
      },
    })

    const promptCard = wrapper.find('[data-testid="full-content-prompt"]')
    expect(promptCard.exists()).toBe(true)
    expect(promptCard.text()).toContain('当前为 RSS 摘要预览')

    const inlineBtn = wrapper.find('[data-testid="fetch-full-btn-inline"]')
    expect(inlineBtn.exists()).toBe(true)
    await inlineBtn.trigger('click')
    expect(wrapper.emitted('fetchFullContent')).toBeTruthy()
  })

  it('ArticleReader 已提取全文时不显示摘要提示卡片', async () => {
    const wrapper = mount(ArticleReader, {
      props: {
        article: mockArticle,
        content: {
          available: true,
          html: '<p>' + '长文正文内容。'.repeat(30) + '</p>',
          text: '长文正文内容。'.repeat(30),
          source: 'fetch',
          fetched_at: '2026-01-01',
          error: null,
        },
      },
    })

    const promptCard = wrapper.find('[data-testid="full-content-prompt"]')
    expect(promptCard.exists()).toBe(false)
  })

  it('ArticleReader 点击正文摘要中的「...查看全文」外链时拦截外部跳转并直接触发 fetchFullContent', async () => {
    const wrapper = mount(ArticleReader, {
      props: {
        article: mockArticle,
        content: {
          available: true,
          html: '<p>🗓️ 本周新预告《银翼杀手2099》终极预告...<a href="https://sspai.com/post/118999" target="_blank">...查看全文</a></p>',
          text: '🗓️ 本周新预告《银翼杀手2099》终极预告...查看全文',
          source: 'feed',
          fetched_at: '2026-01-01',
          error: null,
        },
      },
    })

    const link = wrapper.get('.reading-body a')
    expect(link.text()).toContain('查看全文')

    await link.trigger('click')
    expect(wrapper.emitted('fetchFullContent')).toBeTruthy()
  })

  it('ArticleToolbar 提取发生错误时不会误标为「已提取全文」', async () => {
    const wrapper = mount(ArticleToolbar, {
      props: {
        article: mockArticle,
        content: {
          available: false,
          html: null,
          text: null,
          source: 'fetch',
          fetched_at: '2026-01-01',
          error: '目标站点连接超时',
        },
      },
    })

    await wrapper.get('[data-testid="action-more"]').trigger('click')
    const fetchBtn = wrapper.find('[data-testid="action-fetch-full"]')
    expect(fetchBtn.exists()).toBe(true)
    expect(fetchBtn.text()).not.toContain('已就绪')
    expect(fetchBtn.text()).toContain('提取全文')
  })
})

describe('SidebarNav 导航结构优化与用户模块收纳', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    const session = useSessionStore()
    session.status = {
      authenticated: true,
      user: { id: 1, email: 'user@example.com', display_name: '测试用户', role: 'member' },
      registration_open: false,
      needs_setup: false,
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
        if (url.includes('/api/subscriptions')) {
          return new Response(JSON.stringify({ subscriptions: [], categories: [] }), { status: 200 })
        }
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('主导航仅保留未读文章，订阅源管理与AI智库移出主导航', async () => {
    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(SidebarNav, {
      props: { collapsed: false },
      global: { plugins: [router] },
    })
    await flushPromises()

    // 主导航只有 nav-unread，没有 nav-subscriptions 和 nav-ai
    expect(wrapper.find('[data-testid="nav-unread"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="nav-subscriptions"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="nav-ai"]').exists()).toBe(false)

    // 订阅管理与 AI 智库收纳在左下角用户模块中
    expect(wrapper.find('[data-testid="user-entry-subscriptions"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="user-entry-ai"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="user-profile-button"]').exists()).toBe(true)
  })

  it('点击左下角用户模块的订阅管理或AI智库可正常路由跳转', async () => {
    const router = makeRouter()
    await router.push('/unread')
    const wrapper = mount(SidebarNav, {
      props: { collapsed: false },
      global: { plugins: [router] },
    })
    await flushPromises()

    await wrapper.find('[data-testid="user-entry-subscriptions"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/subscriptions')

    await wrapper.find('[data-testid="user-entry-ai"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/ai')
  })

  it('SidebarNav 在收拢与展开状态下均提供 toggle-left 按钮一键折叠/展开', async () => {
    const ui = useUiStore()
    const router = makeRouter()
    await router.push('/unread')

    // 1. 展开状态下提供收起按钮，点击收起左侧栏
    const wrapperExpanded = mount(SidebarNav, {
      props: { collapsed: false },
      global: { plugins: [router] },
    })
    await flushPromises()
    const foldBtn = wrapperExpanded.find('[data-testid="toggle-left"]')
    expect(foldBtn.exists()).toBe(true)
    expect(foldBtn.attributes('aria-label')).toBe('收起导航')

    expect(ui.leftCollapsed).toBe(false)
    await foldBtn.trigger('click')
    expect(ui.leftCollapsed).toBe(true)

    // 2. 收缩状态下提供展开按钮，点击重新展开左侧栏
    const wrapperCollapsed = mount(SidebarNav, {
      props: { collapsed: true },
      global: { plugins: [router] },
    })
    await flushPromises()
    const unfoldBtn = wrapperCollapsed.find('[data-testid="toggle-left"]')
    expect(unfoldBtn.exists()).toBe(true)
    expect(unfoldBtn.attributes('aria-label')).toBe('展开导航')

    await unfoldBtn.trigger('click')
    expect(ui.leftCollapsed).toBe(false)
  })
})

describe('useFeedStore refreshFeeds 逻辑验证', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('按不同 scope 准确抓取指定订阅源并统计成功与失败数及新增文章数', async () => {
    const refreshedIds: number[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
        if (url.includes('/api/feeds/10/refresh')) {
          refreshedIds.push(10)
          return new Response(JSON.stringify({ ok: true, feed_id: 10, inserted: 2 }), { status: 200 })
        }
        if (url.includes('/api/feeds/20/refresh')) {
          refreshedIds.push(20)
          return new Response(JSON.stringify({ ok: false, feed_id: 20, error: '网络超时' }), { status: 200 })
        }
        if (url.includes('/api/subscriptions')) {
          return new Response(
            JSON.stringify({
              subscriptions: [
                { feed_id: 10, feed: { title: 'Feed 1' }, category: '科技', position: 0, custom_title: null, unread_count: 0, created_at: '' },
                { feed_id: 20, feed: { title: 'Feed 2' }, category: '新闻', position: 1, custom_title: null, unread_count: 0, created_at: '' },
              ],
              categories: ['科技', '新闻'],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({ articles: [], next_cursor: null, has_more: false, page_size: 50 }), { status: 200 })
      }),
    )

    const feeds = useFeedStore()
    await feeds.loadSubscriptions()

    // 1. scope = 'feed' 单源刷新
    feeds.scope = 'feed'
    feeds.feedId = 10
    const res1 = await feeds.refreshFeeds()
    expect(res1).toEqual({ total: 1, succeeded: 1, failed: 0, inserted: 2 })
    expect(refreshedIds).toEqual([10])

    // 2. scope = 'category' 分类刷新
    refreshedIds.length = 0
    feeds.scope = 'category'
    feeds.category = '新闻'
    const res2 = await feeds.refreshFeeds()
    expect(res2).toEqual({ total: 1, succeeded: 0, failed: 1, inserted: 0 })
    expect(refreshedIds).toEqual([20])

    // 3. scope = 'all' 全部源刷新
    refreshedIds.length = 0
    feeds.scope = 'all'
    feeds.feedId = null
    const res3 = await feeds.refreshFeeds()
    expect(res3).toEqual({ total: 2, succeeded: 1, failed: 1, inserted: 2 })
    expect(refreshedIds).toContain(10)
    expect(refreshedIds).toContain(20)
  })

  it('初始未加载订阅列表时，refreshFeeds 会先自动加载订阅而不是误判为 0', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        const url = String(input)
        if (url.includes('/api/subscriptions')) {
          return new Response(
            JSON.stringify({
              subscriptions: [
                { feed_id: 100, feed: { title: 'Auto Loaded Feed' }, category: '', position: 0, custom_title: null, unread_count: 0, created_at: '' },
              ],
              categories: [],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/api/feeds/100/refresh')) {
          return new Response(JSON.stringify({ ok: true, feed_id: 100, inserted: 5 }), { status: 200 })
        }
        if (url.includes('/api/articles/counts')) {
          return new Response(JSON.stringify({ total: 0, feeds: [], categories: [] }), { status: 200 })
        }
        return new Response(JSON.stringify({ articles: [], next_cursor: null, has_more: false, page_size: 50 }), { status: 200 })
      }),
    )

    const feeds = useFeedStore()
    expect(feeds.subscriptions.length).toBe(0)

    const outcome = await feeds.refreshFeeds()
    expect(outcome.total).toBe(1)
    expect(outcome.succeeded).toBe(1)
    expect(outcome.inserted).toBe(5)
  })
})
