// @vitest-environment jsdom
/**
 * `useAnchoredPosition` wiring: a floating panel is placed from its anchor and
 * keeps tracking it while open.
 *
 * The geometry itself needs real layout, which jsdom does not provide. What
 * is asserted here is the wiring the clamp depends on: the
 * listeners and the panel-size observer are attached while open and released on
 * close, a size change replays the placement, and the hook still works where
 * `ResizeObserver` does not exist.
 */
import { useRef } from 'react'
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { useAnchoredPosition } from '../src/useAnchoredPosition.ts'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

/** One recorded `ResizeObserver` instance, so a test can drive its callback. */
interface Recorded {
  callback: ResizeObserverCallback
  observed: Element[]
  disconnected: boolean
}

/**
 * Install a recording `ResizeObserver` double.
 * @returns the list every constructed observer registers itself in.
 */
function stubResizeObserver(): Recorded[] {
  const made: Recorded[] = []
  vi.stubGlobal('ResizeObserver', class {
    private readonly record: Recorded

    constructor(callback: ResizeObserverCallback) {
      this.record = { callback, observed: [], disconnected: false }
      made.push(this.record)
    }

    observe(element: Element) { this.record.observed.push(element) }
    disconnect() { this.record.disconnected = true }
  })
  return made
}

/**
 * Host component that anchors a panel and reports the computed position.
 * @param props - whether the panel is open.
 * @returns the anchor and, while open, the panel carrying the position.
 */
function Host({ open, align, side, anchorKey }: { open: boolean; align?: 'start' | 'end' | 'center'; side?: 'left' | 'right'; anchorKey?: number }) {
  const anchorRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const position = useAnchoredPosition({ open, anchorRef, panelRef, gap: 4, margin: 12,
    ...align === undefined ? {} : { align }, ...side === undefined ? {} : { side },
    ...anchorKey === undefined ? {} : { anchorKey } })
  return (
    <>
      <button key={anchorKey} ref={anchorRef} type="button">anchor</button>
      {open && <div ref={panelRef} data-testid="panel" style={position ?? { visibility: 'hidden' }} />}
    </>
  )
}

describe('useAnchoredPosition', () => {
  it.each([{ fullscreen: false, top: 60 }, { fullscreen: true, top: 20 }])('keeps an anchored panel at $top with fullscreen=$fullscreen', ({ fullscreen, top }) => {
    const root = document.documentElement
    const previous = root.getAttribute('style')
    const priorFullscreen = root.getAttribute('data-fullscreen')
    onTestFinished(() => {
      if (previous === null) root.removeAttribute('style')
      else root.setAttribute('style', previous)
      if (priorFullscreen === null) root.removeAttribute('data-fullscreen')
      else root.setAttribute('data-fullscreen', priorFullscreen)
      vi.restoreAllMocks()
    })
    root.style.setProperty('--dsh-frame-top-clearance', '40px')
    root.toggleAttribute('data-fullscreen', fullscreen)
    vi.spyOn(HTMLButtonElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(100, 0, 200, 10))
    vi.spyOn(HTMLDivElement.prototype, 'offsetHeight', 'get').mockReturnValue(400)
    vi.stubGlobal('innerHeight', 600)
    const { getByTestId } = render(<Host open />)
    expect(getByTestId('panel').style.top).toBe(`${top}px`)
  })

  it('lines the panel up with the anchor\'s right edge when aligned to the end', () => {
    // jsdom lays nothing out: the anchor's rect and the panel's width are stated, and the placement read back.
    const rect = { left: 100, right: 300, top: 10, bottom: 30, width: 200, height: 20, x: 100, y: 10, toJSON: () => ({}) } as DOMRect
    const anchorRect = vi.spyOn(HTMLButtonElement.prototype, 'getBoundingClientRect').mockReturnValue(rect)
    const width = vi.spyOn(HTMLDivElement.prototype, 'offsetWidth', 'get').mockReturnValue(120)
    vi.stubGlobal('innerWidth', 1000)
    vi.stubGlobal('innerHeight', 800)
    try {
      const { getByTestId, rerender } = render(<Host open align="end" />)
      expect(getByTestId('panel').style.left).toBe('180px')
      expect(getByTestId('panel').style.top).toBe('34px')
      rerender(<Host open />)
      expect(getByTestId('panel').style.left).toBe('100px')
    } finally {
      anchorRect.mockRestore()
      width.mockRestore()
    }
  })

  it('observes the panel while open and disconnects when it closes', () => {
    const made = stubResizeObserver()
    const ui = render(<Host open />)

    expect(made).toHaveLength(1)
    expect(made[0]?.observed).toEqual([ui.getByTestId('panel'), ui.getByRole('button')])
    expect(made[0]?.disconnected).toBe(false)

    ui.rerender(<Host open={false} />)

    expect(made[0]?.disconnected).toBe(true)
  })

  it('replaces the panel when its own size changes', () => {
    const made = stubResizeObserver()
    render(<Host open />)
    const before = made[0]?.callback
    expect(before).toBeDefined()

    // A status line appearing inside the panel, or a dragged textarea, changes
    // the height without a scroll or resize event; the observer is the only
    // thing that notices, so driving its callback must not throw.
    expect(() => { before?.([], {} as ResizeObserver) }).not.toThrow()
  })

  it('still places the panel where ResizeObserver does not exist', () => {
    // jsdom's own condition, and any host without the API: the hook must fall
    // back to scroll and resize rather than fail at mount.
    vi.stubGlobal('ResizeObserver', undefined)

    expect(() => render(<Host open />)).not.toThrow()
  })

  it('attaches no listeners while the element is closed', () => {
    const made = stubResizeObserver()
    const add = vi.spyOn(window, 'addEventListener')

    render(<Host open={false} />)

    expect(made).toHaveLength(0)
    expect(add.mock.calls.filter(([type]) => type === 'scroll' || type === 'resize')).toEqual([])
    add.mockRestore()
  })

  it('follows a replacement anchor and nested scrolling, then releases listeners and observers', () => {
    const made = stubResizeObserver()
    let top = 200
    vi.spyOn(HTMLButtonElement.prototype, 'getBoundingClientRect').mockImplementation(() => new DOMRect(300, top, 30, 10))
    vi.spyOn(HTMLDivElement.prototype, 'offsetHeight', 'get').mockReturnValue(80)
    vi.spyOn(HTMLDivElement.prototype, 'offsetWidth', 'get').mockReturnValue(120)
    const add = vi.spyOn(window, 'addEventListener')
    const remove = vi.spyOn(window, 'removeEventListener')
    const view = render(<Host open side="right" align="center" anchorKey={1} />)
    expect(view.getByTestId('panel').style.top).toBe('165px')
    expect(view.getByTestId('panel').style.left).toBe('334px')
    top = 230
    view.rerender(<Host open side="right" align="center" anchorKey={2} />)
    expect(view.getByTestId('panel').style.top).toBe('195px')
    expect(made[0]?.disconnected).toBe(true)
    top = 180
    fireEvent.scroll(view.getByRole('button'))
    expect(view.getByTestId('panel').style.top).toBe('145px')
    top = 250
    fireEvent.resize(window)
    expect(view.getByTestId('panel').style.top).toBe('215px')
    top = 270
    act(() => { made[1]?.callback([], {} as ResizeObserver) })
    expect(view.getByTestId('panel').style.top).toBe('235px')
    view.rerender(<Host open side="left" align="center" anchorKey={2} />)
    expect(view.getByTestId('panel').style.left).toBe('176px')
    view.unmount()
    expect(made.every(observer => observer.disconnected)).toBe(true)
    for (const call of add.mock.calls.filter(([type]) => type === 'scroll' || type === 'resize')) {
      expect(remove.mock.calls).toContainEqual(call)
    }
  })
})
