import { afterEach, describe, expect, it, vi } from 'vitest'
import { apply } from '../src/client/index.ts'

class EventSourceStub {
  static urls: string[] = []

  constructor(url: string | URL) {
    EventSourceStub.urls.push(String(url))
  }

  addEventListener(): void {}
  close(): void {}
}

afterEach(() => {
  EventSourceStub.urls = []
  vi.unstubAllGlobals()
})

describe('client HMR endpoint', () => {
  it('prefixes the SSE route with the embedded static host path', () => {
    vi.stubGlobal('EventSource', EventSourceStub)
    vi.stubGlobal('__DSH_STATIC_BASE_PATH__', '/api/v1/wanglab/dsh/')
    const disposers: Array<() => void> = []
    const ctx = {
      modules: {},
      loader: {},
      logger: { warn: vi.fn(), error: vi.fn() },
      effect: (mount: () => () => void) => { disposers.push(mount()) },
    }

    apply(ctx as never)

    expect(EventSourceStub.urls).toEqual(['/api/v1/wanglab/dsh/plugins/events'])
    disposers.forEach((dispose) => { dispose() })
  })
})
