import { mount } from '@vue/test-utils'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import PageHeader from '../components/PageHeader.vue'
import AssistantPanel from '../components/AssistantPanel.vue'
import HomeCategorySection from '../views/home/HomeCategorySection.vue'
import { useSettingsStore } from '../stores/settings'
import { buildCustomFontStack, ensureWebFontLoaded } from '../utils/font'

describe('UI 与排版功能增强验证', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    document.head.querySelectorAll('link[id^="webfont-"]').forEach((el) => el.remove())
  })

  it('日历全局中文语言环境：dayjs 成功注册 zh-cn', () => {
    dayjs.locale('zh-cn')
    expect(dayjs.locale()).toBe('zh-cn')
  })

  it('PageHeader 全站统一基准线：高度严格为 h-14 (56px)', () => {
    const wrapper = mount(PageHeader, {
      props: {
        title: '测试页面',
        subtitle: '全站高度基准线校验',
      },
    })
    const header = wrapper.find('header')
    expect(header.classes()).toContain('h-14')
    expect(header.classes()).not.toContain('h-16')
  })

  it('AI 助手分段数据栏切换器：呈现 3 列分段控制器结构', () => {
    const wrapper = mount(AssistantPanel)
    const segmentedTrack = wrapper.find('.grid-cols-3')
    expect(segmentedTrack.exists()).toBe(true)

    // 检查 3 个上下文 Tab 胶囊
    expect(wrapper.find('[data-testid="context-article"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="context-kb"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="context-batch"]').exists()).toBe(true)
  })

  it('自定义字体智能字体栈与动态 WebFont 注入生效', () => {
    const kaitiStack = buildCustomFontStack('霞鹜文楷')
    expect(kaitiStack).toContain('霞鹜文楷')
    expect(kaitiStack).toContain('LXGW WenKai')
    expect(kaitiStack).toContain('KaiTi')

    const songStack = buildCustomFontStack('思源宋体')
    expect(songStack).toContain('Source Han Serif SC')
    expect(songStack).toContain('SimSun')

    // 测试动态注入 WebFont
    ensureWebFontLoaded('霞鹜文楷')
    const link = document.getElementById('webfont-lxgw-wenkai') as HTMLLinkElement | null
    expect(link).not.toBeNull()
    expect(link?.href).toContain('lxgw-wenkai')

    // 测试 settings store 联动注入 documentElement
    const settings = useSettingsStore()
    settings.fontFamily = 'custom'
    settings.customFont = '霞鹜文楷'
    settings.applyReaderStyles()

    const rootFontFamily = document.documentElement.style.getPropertyValue('--reading-font-family')
    expect(rootFontFamily).toContain('LXGW WenKai')
    expect(rootFontFamily).toContain('KaiTi')
  })

  it('主页分类新闻超量时自动启用横向滚动轨道与步进微按钮', () => {
    const fakeArticles = Array.from({ length: 6 }, (_, i) => ({
      id: i + 1,
      feed_id: 1,
      title: `测试新闻 ${i + 1}`,
      url: `https://example.com/${i + 1}`,
      author: 'Author',
      published_at: new Date().toISOString(),
      summary: '摘要内容',
      is_read: false,
      is_starred: false,
      is_later: false,
      reading_time: 2,
    }))

    // 超过 3 篇时进入横向滑动轨道模式
    const wrapperMany = mount(HomeCategorySection, {
      props: {
        categoryName: '技术/AI',
        articles: fakeArticles as any,
        events: [],
      },
    })

    expect(wrapperMany.find('[data-testid="category-scroll-track"]').exists()).toBe(true)
    expect(wrapperMany.findAll('button[title="向左滑动"]').length).toBe(1)
    expect(wrapperMany.findAll('button[title="向右滑动"]').length).toBe(1)

    // 不超过 3 篇时进入标准网格模式
    const wrapperFew = mount(HomeCategorySection, {
      props: {
        categoryName: '科普',
        articles: fakeArticles.slice(0, 2) as any,
        events: [],
      },
    })
    expect(wrapperFew.find('[data-testid="category-scroll-track"]').exists()).toBe(false)
  })
})
