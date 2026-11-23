// SSE error 帧必须终止读取，不再触发 onDone。

import { describe, expect, it, vi } from 'vitest'
import { streamPost } from '@/api'

function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder()
      for (const frame of frames) controller.enqueue(encoder.encode(frame))
      controller.close()
    },
  })
  return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } })
}

describe('streamPost', () => {
  it('收到 error 帧后不再调用 onDone', async () => {
    const onDone = vi.fn()
    const onError = vi.fn()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sseResponse([
          'event: error\ndata: {"error":"上游限流"}\n\n',
          'event: done\ndata: {}\n\n',
        ]),
      ),
    )

    streamPost('/api/x', {}, { onChunk: () => {}, onDone, onError })
    await vi.waitFor(() => expect(onError).toHaveBeenCalled())

    expect(onError).toHaveBeenCalledWith('上游限流')
    expect(onDone).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('正常帧结束后调用一次 onDone', async () => {
    const onDone = vi.fn()
    const chunks: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sseResponse(['data: 第一段\n\n', 'data: 第二段\n\n', 'event: done\ndata: {}\n\n']),
      ),
    )

    streamPost(
      '/api/x',
      {},
      { onChunk: (text) => chunks.push(text), onDone, onError: () => {} },
    )
    await vi.waitFor(() => expect(onDone).toHaveBeenCalled())

    expect(chunks).toEqual(['第一段', '第二段'])
    expect(onDone).toHaveBeenCalledTimes(1)
    vi.unstubAllGlobals()
  })
})
