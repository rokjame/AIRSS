import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FeedFavicon from '../components/FeedFavicon.vue'

/** 按组件里的 RETRY_DELAYS_MS 推进定时器，让下一次重试真正发生。 */
const RETRY_DELAYS_MS = [800, 2400, 6000]

describe('FeedFavicon.vue', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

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

  it('图片加载成功前回退徽标已在下面垫着，加载后图片淡入覆盖', async () => {
    const wrapper = mount(FeedFavicon, {
      props: { imageUrl: 'https://example.com/a.png', title: '甲', size: 16 },
    })

    const img = wrapper.find('img')
    expect(img.classes()).toContain('opacity-0')
    expect(wrapper.find('svg').exists()).toBe(true)

    await img.trigger('load')
    expect(wrapper.find('img').classes()).toContain('opacity-100')
  })

  it('一次加载失败不立刻放弃，而是稍后重试', async () => {
    vi.useFakeTimers()
    const wrapper = mount(FeedFavicon, {
      props: { imageUrl: 'https://example.com/a.png', title: '甲', size: 16 },
    })

    await wrapper.find('img').trigger('error')
    // 还在等重试，图片元素留在原位
    expect(wrapper.find('img').exists()).toBe(true)

    vi.advanceTimersByTime(RETRY_DELAYS_MS[0] ?? 0)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('img').exists()).toBe(true)
  })

  it('重试用尽后才切到纯回退徽标', async () => {
    vi.useFakeTimers()
    const wrapper = mount(FeedFavicon, {
      props: { imageUrl: 'https://example.com/a.png', title: '甲', size: 16 },
    })

    for (let attempt = 0; attempt < RETRY_DELAYS_MS.length; attempt += 1) {
      await wrapper.find('img').trigger('error')
      vi.advanceTimersByTime(RETRY_DELAYS_MS[attempt] ?? 0)
      await wrapper.vm.$nextTick()
    }

    await wrapper.find('img').trigger('error')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.find('svg').exists()).toBe(true)
  })

  it('网络恢复后自动重试，不必整页刷新', async () => {
    vi.useFakeTimers()
    const wrapper = mount(FeedFavicon, {
      props: { imageUrl: 'https://example.com/a.png', title: '甲', size: 16 },
    })

    for (let attempt = 0; attempt < RETRY_DELAYS_MS.length; attempt += 1) {
      await wrapper.find('img').trigger('error')
      vi.advanceTimersByTime(RETRY_DELAYS_MS[attempt] ?? 0)
      await wrapper.vm.$nextTick()
    }
    await wrapper.find('img').trigger('error')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('img').exists()).toBe(false)

    window.dispatchEvent(new Event('online'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('img').exists()).toBe(true)
  })

  it('imageUrl 变化时重置重试计数，新地址重新尝试', async () => {
    vi.useFakeTimers()
    const wrapper = mount(FeedFavicon, {
      props: { imageUrl: 'https://example.com/old.png', title: '甲', size: 16 },
    })

    for (let attempt = 0; attempt < RETRY_DELAYS_MS.length; attempt += 1) {
      await wrapper.find('img').trigger('error')
      vi.advanceTimersByTime(RETRY_DELAYS_MS[attempt] ?? 0)
      await wrapper.vm.$nextTick()
    }
    await wrapper.find('img').trigger('error')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('img').exists()).toBe(false)

    await wrapper.setProps({ imageUrl: 'https://example.com/new.png' })
    const img = wrapper.find('img')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('https://example.com/new.png')
  })

  it('卸载时清掉待执行的定时器，避免泄漏', async () => {
    vi.useFakeTimers()
    const wrapper = mount(FeedFavicon, {
      props: { imageUrl: 'https://example.com/a.png', title: '甲', size: 16 },
    })

    await wrapper.find('img').trigger('error')
    wrapper.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
