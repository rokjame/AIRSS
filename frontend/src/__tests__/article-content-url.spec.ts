import { afterEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api'

/**
 * 正文接口的查询串。
 *
 * 预取只能走 `local_only`，一旦这个参数没拼上，后台就会替用户去抓外站，
 * 而界面上看不出任何区别——所以这里锁死 URL 的拼法。
 */

function stubFetch(): string[] {
  const seen: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      seen.push(String(input))
      return new Response(
        JSON.stringify({
          available: false,
          html: null,
          text: null,
          source: '',
          fetched_at: '',
          error: null,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    }),
  )
  return seen
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('api.articleContent', () => {
  it('默认请求不带任何参数', async () => {
    const seen = stubFetch()
    await api.articleContent(12)
    expect(seen).toEqual(['/api/articles/12/content'])
  })

  it('force 单独使用时只带 force', async () => {
    const seen = stubFetch()
    await api.articleContent(12, true)
    expect(seen).toEqual(['/api/articles/12/content?force=true'])
  })

  it('localOnly 单独使用时只带 local_only', async () => {
    const seen = stubFetch()
    await api.articleContent(12, false, true)
    expect(seen).toEqual(['/api/articles/12/content?local_only=true'])
  })

  it('两个都开时按固定顺序拼在一起', async () => {
    const seen = stubFetch()
    await api.articleContent(12, true, true)
    expect(seen).toEqual(['/api/articles/12/content?force=true&local_only=true'])
  })
})
