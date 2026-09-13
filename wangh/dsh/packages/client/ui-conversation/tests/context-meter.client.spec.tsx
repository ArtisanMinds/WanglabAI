// @vitest-environment jsdom
// ContextMeter (composer trailing control): occupancy ring gating, the
// click-open breakdown panel, centered compaction confirmation, and close gestures.

import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn, zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/index.ts'
import { ContextMeter, type ContextMeterProps } from '../src/client/skeleton/ContextMeter.tsx'
import css from '../src/client/skeleton/ContextMeter.module.css'
import { en, zh } from '../src/client/locales.ts'

afterEach(cleanup)

// Mirrors the real lookup chain (conversation namespace, then common).
const t = makeTranslate(zh, commonZh) as ContextMeterProps['t']
const tEn = makeTranslate(en, commonEn) as ContextMeterProps['t']

const BREAKDOWN = { systemTokens: 120, toolsTokens: 21_500, messageTokens: 477_000 }

const segmentClass = css.segment
if (segmentClass === undefined) throw new Error('segment class missing from ContextMeter.module.css')

/** Stub the projection seat: a key-addressed table of whole values. */
function projections(values: Record<string, unknown>): ContextMeterProps['useProjection'] {
  return (key: string) => values[key]
}

function meter(values: Record<string, unknown>, translate: ContextMeterProps['t'] = t) {
  return render(<ContextMeter useProjection={projections(values)} t={translate} />)
}

describe('ContextMeter', () => {
  it.each([['Chinese', t], ['English', tEn]] as const)('opens a separate %s confirmation before compacting', async (_, translate) => {
    const command = vi.fn(async () => true)
    const view = render(<ContextMeter useProjection={projections({ contextPressure: { pressureTokens: 200_000, contextWindow: 256_000 } })} t={translate} command={command} />)
    const trigger = view.getByRole('button', { name: translate('context.aria', { percent: '78%' }) })
    fireEvent.click(trigger)
    fireEvent.click(view.getByRole('button', { name: translate('context.compact') }))
    expect(command).not.toHaveBeenCalled()
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
    expect(view.getByRole('dialog', { name: translate('context.compact') }).getAttribute('aria-modal')).toBe('true')
    expect(view.getByText(translate('context.confirm'))).toBeTruthy()
    expect(document.activeElement).toBe(view.getByRole('button', { name: translate('context.cancel') }))
    fireEvent.click(view.getByRole('button', { name: translate('context.confirmAction') }))
    await waitFor(() => { expect(view.queryByRole('dialog')).toBeNull() })
    expect(command).toHaveBeenCalledExactlyOnceWith('/compact')
    expect(document.activeElement).toBe(trigger)
  })

  it.each(['cancel', 'close', 'escape'] as const)('dismisses confirmation with %s without compacting', (gesture) => {
    const command = vi.fn(async () => true)
    const view = render(<ContextMeter useProjection={projections({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } })} t={tEn} command={command} />)
    const trigger = view.getByRole('button', { name: '25% of context used' })
    fireEvent.click(trigger)
    fireEvent.click(view.getByRole('button', { name: tEn('context.compact') }))
    if (gesture === 'escape') fireEvent.keyDown(document, { key: 'Escape' })
    else fireEvent.click(view.getByRole('button', { name: tEn(gesture === 'cancel' ? 'context.cancel' : 'close') }))
    expect(view.queryByRole('dialog')).toBeNull()
    expect(command).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(trigger)
  })

  it.each(['declined', 'failed'] as const)('keeps a %s compaction in the confirmation for retry', async (failure) => {
    const command = vi.fn<(line: string) => Promise<boolean>>()
    if (failure === 'declined') command.mockResolvedValueOnce(false)
    else command.mockRejectedValueOnce(new Error('command unavailable'))
    command.mockResolvedValueOnce(true)
    const view = render(<ContextMeter useProjection={projections({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } })} t={tEn} command={command} />)
    fireEvent.click(view.getByRole('button', { name: '25% of context used' }))
    fireEvent.click(view.getByRole('button', { name: tEn('context.compact') }))
    fireEvent.click(view.getByRole('button', { name: tEn('context.confirmAction') }))
    await waitFor(() => { expect(view.getByRole('alert').textContent).toBe(tEn('context.failed')) })
    expect(view.getByRole('dialog', { name: tEn('context.compact') })).toBeTruthy()
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
    fireEvent.click(view.getByRole('button', { name: tEn('context.confirmAction') }))
    await waitFor(() => { expect(view.queryByRole('dialog')).toBeNull() })
    expect(command).toHaveBeenCalledTimes(2)
  })

  it('prevents duplicate submissions while waiting for command acceptance', async () => {
    let accept!: (value: boolean) => void
    const pending = new Promise<boolean>((resolve) => { accept = resolve })
    const command = vi.fn(() => pending)
    const view = render(<ContextMeter useProjection={projections({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } })} t={tEn} command={command} />)
    fireEvent.click(view.getByRole('button', { name: '25% of context used' }))
    fireEvent.click(view.getByRole('button', { name: tEn('context.compact') }))
    const confirm = view.getByRole('button', { name: tEn('context.confirmAction') })
    fireEvent.click(confirm)
    fireEvent.click(confirm)
    expect(command).toHaveBeenCalledExactlyOnceWith('/compact')
    expect(view.getByRole('button', { name: tEn('context.compacting') }).hasAttribute('disabled')).toBe(true)
    expect(view.getByRole('button', { name: tEn('context.cancel') }).hasAttribute('disabled')).toBe(true)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(view.getByRole('dialog', { name: tEn('context.compact') })).toBeTruthy()
    await act(async () => { accept(true) })
    expect(view.queryByRole('dialog')).toBeNull()
  })

  it('honors generation locks before and after opening the confirmation', () => {
    const command = vi.fn(async () => true)
    const props = { useProjection: projections({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } }), t: tEn, command }
    const view = render(<ContextMeter {...props} disabled />)
    fireEvent.click(view.getByRole('button', { name: '25% of context used' }))
    const compact = view.getByRole('button', { name: tEn('context.compact') })
    expect(compact.hasAttribute('disabled')).toBe(true)
    fireEvent.click(compact)
    expect(view.queryByRole('dialog', { name: tEn('context.compact') })).toBeNull()
    view.rerender(<ContextMeter {...props} />)
    fireEvent.click(compact)
    view.rerender(<ContextMeter {...props} disabled />)
    const confirm = view.getByRole('button', { name: tEn('context.confirmAction') })
    expect(confirm.hasAttribute('disabled')).toBe(true)
    fireEvent.click(confirm)
    expect(command).not.toHaveBeenCalled()
    fireEvent.click(view.getByRole('button', { name: tEn('context.cancel') }))
    expect(view.queryByRole('dialog')).toBeNull()
  })

  it.each(['capacity', 'command'] as const)('closes confirmation when %s becomes unavailable', (missing) => {
    const command = vi.fn(async () => true)
    const props = { useProjection: projections({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } }), t: tEn, command }
    const view = render(<ContextMeter {...props} />)
    fireEvent.click(view.getByRole('button', { name: '25% of context used' }))
    fireEvent.click(view.getByRole('button', { name: tEn('context.compact') }))
    if (missing === 'capacity') view.rerender(<ContextMeter {...props} useProjection={projections({})} />)
    else view.rerender(<ContextMeter useProjection={props.useProjection} t={tEn} />)
    expect(view.queryByRole('dialog')).toBeNull()
    view.rerender(<ContextMeter {...props} />)
    expect(view.queryByRole('dialog')).toBeNull()
    expect(command).not.toHaveBeenCalled()
  })

  it.each([[199_999, 'normal'], [200_000, 'warning'], [220_000, 'critical']] as const)(
    'applies the context warning at %i tokens', (pressureTokens, tone) => {
      const view = meter({ contextPressure: { pressureTokens, contextWindow: 256_000 } })
      expect(view.container.querySelector('[data-tone]')?.getAttribute('data-tone')).toBe(tone)
    },
  )

  it('renders nothing until both pressure and capacity are known', () => {
    expect(meter({}).container.textContent).toBe('')
    expect(meter({ contextPressure: { pressureTokens: 32_000 } }).container.textContent).toBe('')
    expect(meter({ contextPressure: { contextWindow: 128_000 } }).container.textContent).toBe('')
  })

  it('shows the occupancy ring and opens the breakdown panel on click', () => {
    const view = meter({
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    const trigger = view.getByRole('button', { name: '上下文已用 25%' })
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
    fireEvent.click(trigger)
    const panel = view.container.querySelector('[role="dialog"]')!
    expect(panel.textContent).toContain('~32K / 128K')
    expect(panel.textContent).toContain('25%')
    expect(panel.textContent).toContain('上下文已用')
    expect(panel.textContent).toContain('系统提示词~120')
    expect(panel.textContent).toContain('工具~21.5K')
    expect(panel.textContent).toContain('对话消息~477K')
    // The occupancy bar splits into one colored segment per composition row.
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(3)
    // Clicking the trigger again toggles the panel shut.
    fireEvent.click(trigger)
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
  })

  it('lets each locale own the headline word order around the reading', () => {
    const values = {
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    }
    const zhView = meter(values)
    fireEvent.click(zhView.getByRole('button', { name: '上下文已用 25%' }))
    // The reading follows the label in Chinese and leads it in English; both
    // headers read as one sentence rather than a concatenated fragment.
    expect(zhView.container.querySelector('[role="dialog"]')!.textContent)
      .toMatch(/^上下文已用25%/)
    const enView = meter(values, tEn)
    fireEvent.click(enView.getByRole('button', { name: '25% of context used' }))
    expect(enView.container.querySelector('[role="dialog"]')!.textContent)
      .toMatch(/^25%of context used/)
  })

  it('draws no bar segment at zero occupancy', () => {
    const view = meter({
      contextPressure: { pressureTokens: 0, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 0%' }))
    const panel = view.container.querySelector('[role="dialog"]')!
    // `.segment` carries a min-width, so a zero-width part would still paint a
    // filled sliver over an empty context.
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(0)
    expect(panel.textContent).toContain('~0 / 128K')
  })

  it('reads the ring from the projected figure so a compaction shows at once', () => {
    // Same provider sample, a surface a compaction just shrank: the ring must
    // follow the projection rather than the sample it is anchored to.
    const view = meter({
      contextPressure: {
        pressureTokens: 32_000, projectedTokens: 3_000, contextWindow: 128_000,
        lastCompaction: { beforeTokens: 32_000, afterTokens: 3_000 },
      },
      contextBreakdown: BREAKDOWN,
    })
    const trigger = view.getByRole('button', { name: '上下文已用 2%' })
    fireEvent.click(trigger)
    expect(view.container.querySelector('[role="dialog"]')!.textContent).toContain('~3K / 128K')
    expect(view.getByText('~32K \u2192 ~3K')).toBeTruthy()
  })

  it('omits the composition rows while the contextBreakdown projection is absent', () => {
    const view = meter({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 25%' }))
    const panel = view.container.querySelector('[role="dialog"]')!
    expect(panel.textContent).toContain('~32K / 128K')
    expect(panel.textContent).not.toContain('系统提示词')
    expect(panel.textContent).not.toContain('对话消息')
    // Without composition shares, the bar falls back to one plain segment.
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(1)
  })

  it('closes when capacity disappears and stays closed when it returns', () => {
    let values: Record<string, unknown> = {
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    }
    const view = render(<ContextMeter useProjection={(key: string) => values[key]} t={t} />)
    fireEvent.click(view.getByRole('button', { name: '上下文已用 25%' }))
    expect(view.container.querySelector('[role="dialog"]')).not.toBeNull()

    values = { contextPressure: { pressureTokens: 32_000 }, contextBreakdown: BREAKDOWN }
    view.rerender(<ContextMeter useProjection={(key: string) => values[key]} t={t} />)
    expect(view.container.textContent).toBe('')

    values = {
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    }
    view.rerender(<ContextMeter useProjection={(key: string) => values[key]} t={t} />)
    expect(view.getByRole('button', { name: '上下文已用 25%' }).getAttribute('aria-expanded')).toBe('false')
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
  })

  it('closes on outside pointerdown and Escape — but not inside clicks', () => {
    const view = meter({
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    const trigger = view.getByRole('button', { name: '上下文已用 25%' })
    const openPanel = () => {
      fireEvent.click(trigger)
      return view.container.querySelector('[role="dialog"]')!
    }
    // A pointerdown inside the panel keeps it open; outside closes it.
    const again = openPanel()
    fireEvent.pointerDown(again)
    expect(view.container.querySelector('[role="dialog"]')).not.toBeNull()
    fireEvent.pointerDown(document.body)
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
    // Escape.
    openPanel()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(view.container.querySelector('[role="dialog"]')).toBeNull()
  })
})
