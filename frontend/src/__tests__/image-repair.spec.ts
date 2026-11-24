// ArticleReader 的图片失败重抓：只在 Telegram 的限时图报错时触发，且每篇只试一次。
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/utils/mediaProxy', () => ({
  mediaCacheEnabled: () => Promise.resolve(false),
  proxyImagesInHtml: (html: string) => html,
}))

vi.mock('@/utils/blankPoster', () => ({
  collapseBlankPosters: () => Promise.resolve(),
}))

import ArticleReader from '@/components/ArticleReader.vue'

const ARTICLE = {
  id: 5034,
  feed_id: 15,
  feed_title: '竹新社',
  title: '一条测试标题',
  url: 'https://t.me/tnews365/35777',
  author: null,
  published_at: '2026-11-20T16:33:22Z',
  published_exact: true,
  image_url: null,
  audio_url: null,
  summary: null,
  is_read: false,
  is_favorite: false,
  is_read_later: false,
  is_hidden: false,
}

function contentWithImage(src: string) {
  return {
    available: true,
    html: `<figure><img src="${src}" alt=""></figure><p>正文一段。</p>`,
    text: '正文一段。',
    source: 'fetch',
    fetched_at: '2026-11-20T16:33:22Z',
    error: null,
  }
}

async function mountReader(html: string) {
  const wrapper = mount(ArticleReader, {
    props: { article: ARTICLE, content: { ...contentWithImage(''), html }, loading: false },
    global: { stubs: { 'a-tooltip': true } },
  })
  await new Promise((r) => setTimeout(r, 0))
  return wrapper
}

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('ArticleReader 图片失败自愈', () => {
  it('Telegram 的图片报错时请求重抓正文', async () => {
    const wrapper = await mountReader(contentWithImage('https://cdn5.telesco.pe/file/abc.jpg').html)
    const img = wrapper.find('img')
    expect(img.exists()).toBe(true)

    await img.trigger('error')
    expect(wrapper.emitted('repairImages')).toHaveLength(1)
  })

  it('同一张图不会反复触发重抓', async () => {
    const wrapper = await mountReader(contentWithImage('https://cdn5.telesco.pe/file/abc.jpg').html)
    const img = wrapper.find('img')

    await img.trigger('error')
    await img.trigger('error')
    await img.trigger('error')
    expect(wrapper.emitted('repairImages')).toHaveLength(1)
  })

  it('其他站点的图片报错不触发重抓', async () => {
    const wrapper = await mountReader(
      contentWithImage('https://img.example.com/a.png').html,
    )
    await wrapper.find('img').trigger('error')
    expect(wrapper.emitted('repairImages')).toBeUndefined()
  })

  it('走过本站图片代理时也要认出源站域名', async () => {
    const proxied =
      '/api/media/proxy?url=' +
      encodeURIComponent('https://cdn1.telesco.pe/file/xyz.jpg')
    const wrapper = await mountReader(contentWithImage(proxied).html)
    await wrapper.find('img').trigger('error')
    expect(wrapper.emitted('repairImages')).toHaveLength(1)
  })
})
