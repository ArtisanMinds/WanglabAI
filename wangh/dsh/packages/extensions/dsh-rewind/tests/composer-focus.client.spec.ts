// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { isMobileDevice } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { apply, type ClientContext } from '../src/client/index.ts'
import type { RewindFace } from '../src/client/face.ts'
import { closePopover } from '../src/client/popover.ts'
import { writeComposer } from '../src/client/rewind-flow.ts'
import { CLASS } from '../src/client/styles.ts'

vi.mock('@deepseek-ai/dsh-client-ui-primitives/client', async importOriginal => ({
  ...await importOriginal<typeof import('@deepseek-ai/dsh-client-ui-primitives/client')>(),
  isMobileDevice: vi.fn(),
}))
vi.mock('../src/client/pending-mount.tsx', () => ({ createPendingBridge: () => () => null }))

const sessionId = 'rewind-session'

afterEach(() => {
  vi.unstubAllGlobals()
  closePopover()
  document.body.replaceChildren()
})

it.each([{ device: 'desktop', mobile: false }, { device: 'mobile', mobile: true }])(
  'restores composer focus after dismissal on $device according to the device focus policy',
  ({ mobile }) => {
    vi.mocked(isMobileDevice).mockReturnValue(mobile)
    const focus = vi.fn()
    const dispose: (() => void)[] = []
    const binding = { session: { sessionId, getSnapshot: () => ({ subagent: null }) } }
    const services = new Map<string, unknown>([
      ['commandUi', { register: () => () => {}, dismiss: () => {} }],
      ['conversation', { input: { for: () => ({ setDraft: vi.fn(), focus }) } }],
    ])
    const ctx = {
      effect: (execute: () => Iterable<unknown> | (() => void)) => {
        const result = execute()
        if (typeof result === 'function') dispose.push(result)
        else for (const item of result) if (typeof item === 'function') dispose.push(item as () => void)
      },
      locale: { register: () => {}, bind: () => (key: string) => key },
      sessions: {
        binding: () => binding,
        scope: () => ({}),
        list: { getSnapshot: () => ({ ids: [], byId: {} }), subscribe: () => () => {} },
      },
      slots: { inject: () => () => {}, entries: () => [], subscribe: () => () => {} },
      configForms: { get: () => undefined },
      on: () => () => {},
      get: (key: string) => services.get(key),
      provide: (key: string, service: unknown) => services.set(key, service),
    } as unknown as ClientContext
    try {
      apply(ctx)
      const anchor = document.body.appendChild(document.createElement('button'))
      const rewind = services.get('dshRewind') as RewindFace
      expect(rewind.buttons.open({ sessionId, seq: 1, anchor })).toBe(true)
      expect(document.querySelector('[role="dialog"]')).toBeTruthy()
      document.querySelector<HTMLButtonElement>(`.${CLASS.popoverGhost}`)!.click()
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      expect(focus).toHaveBeenCalledTimes(mobile ? 0 : 1)
    } finally {
      for (const release of dispose.reverse()) release()
    }
  },
)

it.each([{ device: 'desktop', mobile: false }, { device: 'mobile', mobile: true }])(
  'refills the $device draft through the DOM fallback',
  ({ mobile }) => {
    vi.mocked(isMobileDevice).mockReturnValue(mobile)
    const conversation = document.body.appendChild(document.createElement('div'))
    conversation.setAttribute('data-conversation-session', sessionId)
    const editable = conversation.appendChild(document.createElement('div'))
    editable.setAttribute('data-composer-input', '')
    editable.setAttribute('contenteditable', 'true')
    const input = vi.fn()
    editable.addEventListener('input', input)

    expect(writeComposer('rewound text', undefined, sessionId)).toBe(true)
    expect(editable.textContent).toBe('rewound text')
    expect(input).toHaveBeenCalledOnce()
    expect(document.activeElement).toBe(mobile ? document.body : editable)
  },
)
