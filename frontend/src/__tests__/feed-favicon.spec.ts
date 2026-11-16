import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import FeedFavicon from '../components/FeedFavicon.vue'

describe('FeedFavicon.vue', () => {
  it('当提供合法 imageUrl 时优先渲染 img 标签', () => {
    const wrapper = mount(FeedFavicon, {
      props: {
        imageUrl: 'https://example.com/favicon.ico',
        title: '测试站点',
        size: 16,
      },
    })

    const img = wrapper.find('img')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('https://example.com/favicon.ico')
    expect(img.attributes('alt')).toBe('测试站点')
    expect(img.attributes('referrerpolicy')).toBe('no-referrer')
  })

  it('当 imageUrl 为空时优雅回退渲染主题自适应 RSS 矢量图标', () => {
    const wrapper = mount(FeedFavicon, {
      props: {
        imageUrl: '',
        title: '无图标订阅源',
        size: 16,
      },
    })

    expect(wrapper.find('img').exists()).toBe(false)
    const svg = wrapper.find('svg')
    expect(svg.exists()).toBe(true)
    expect(svg.find('circle').exists()).toBe(true)
    expect(svg.findAll('path').length).toBe(2)
  })

  it('当图片触发 error 事件时自动切换回退矢量图标', async () => {
    const wrapper = mount(FeedFavicon, {
      props: {
        imageUrl: 'https://broken.invalid/icon.png',
        title: '失效图标',
        size: 16,
      },
    })

    const img = wrapper.find('img')
    expect(img.exists()).toBe(true)

    // 触发图片加载失败事件
    await img.trigger('error')

    // 验证 img 隐藏，fallback 矢量 svg 显现
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.find('svg').exists()).toBe(true)
  })
})
