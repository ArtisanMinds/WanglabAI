import { useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { WebLinksAddon } from '@xterm/addon-web-links'
import '@xterm/xterm/css/xterm.css'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { ThemeSnapshot } from '@deepseek-ai/dsh-client-ui-theme/client'
import { TerminalTheme } from './terminal-theme.ts'
import type { EmbeddedTerminalFace, TerminalSlot } from './embedded.tsx'
import css from './TerminalPanel.module.css'

type TerminalPanelProps = Pick<
  EmbeddedTerminalFace,
  'createTerminal' | 'connectTerminal' | 'closeTerminal'
> & {
  id: string
  chatId: string
  slot: TerminalSlot
  active: boolean
  theme: ThemeSnapshot
  t: TranslateNS<'sidebarTerminal'>
}

export function EmbeddedTerminalPanel({
  id, chatId, slot, active, theme, createTerminal, connectTerminal, closeTerminal, t,
}: TerminalPanelProps) {
  const host = useRef<HTMLDivElement>(null)
  const colors = useRef<TerminalTheme>(undefined)
  const activeRef = useRef(active)
  activeRef.current = active
  const activate = useRef<() => void>(() => {})
  const [attempt, setAttempt] = useState(0)
  const [phase, setPhase] = useState<'connecting' | 'ready' | 'closed' | 'error'>('connecting')
  const [error, setError] = useState('')

  useEffect(() => {
    const element = host.current
    if (element === null) {
      setPhase('error')
      setError(t('unavailable'))
      return
    }

    let disposed = false
    let socket: WebSocket | undefined
    let closePath: string | undefined
    let outputEnd: number | undefined
    let flowControl = false
    let sentSize = ''
    const terminal = new Terminal({
      allowTransparency: true,
      convertEol: true,
      cursorBlink: true,
      cursorStyle: 'bar',
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
      fontSize: 12,
      lineHeight: 1.25,
      scrollback: 5000,
    })
    const fit = new FitAddon()
    terminal.loadAddon(fit)
    terminal.loadAddon(new WebLinksAddon())
    terminal.open(element)
    const palette = new TerminalTheme(terminal)
    colors.current = palette

    const sendSize = (): void => {
      if (!activeRef.current) return
      try {
        fit.fit()
      } catch (terminalViewportError) {
        // A hidden or retiring viewport has no measurable terminal dimensions.
        return
      }
      if (socket?.readyState === WebSocket.OPEN) {
        const size = `${terminal.cols}:${terminal.rows}`
        if (size === sentSize) return
        sentSize = size
        socket.send(JSON.stringify({ type: 'resize', cols: terminal.cols, rows: terminal.rows }))
      }
    }
    activate.current = () => {
      sendSize()
      terminal.focus()
    }
    const observer = typeof ResizeObserver === 'undefined'
      ? undefined
      : new ResizeObserver(sendSize)
    observer?.observe(element)
    const encoder = new TextEncoder()
    const data = terminal.onData((value) => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(encoder.encode(value))
    })
    const binary = terminal.onBinary((value) => {
      if (socket?.readyState !== WebSocket.OPEN) return
      const bytes = new Uint8Array(value.length)
      for (let index = 0; index < value.length; index++) bytes[index] = value.charCodeAt(index)
      socket.send(bytes)
    })

    setPhase('connecting')
    setError('')
    void createTerminal(chatId, slot).then((lease) => {
      if (disposed) {
        closeTerminal(lease.closePath)
        return
      }
      closePath = lease.closePath
      socket = connectTerminal(lease.wsPath)
      socket.binaryType = 'arraybuffer'
      socket.onopen = () => {
        if (disposed) return
        setPhase('ready')
      }
      socket.onmessage = (event) => {
        if (disposed) return
        if (typeof event.data === 'string') {
          let control: unknown
          try { control = JSON.parse(event.data) }
          catch (nonJsonOutput) { /* Older executors may send plain terminal text. */ }
          if (control !== null && typeof control === 'object' && 'type' in control) {
            if (control.type === 'flow_control') { flowControl = true; return }
            if (control.type === 'output' && 'end' in control && typeof control.end === 'number'
              && Number.isSafeInteger(control.end) && control.end >= 0) { outputEnd = control.end; return }
          }
          terminal.write(event.data)
          return
        }
        const end = outputEnd
        outputEnd = undefined
        const written = (): void => {
          if (!disposed && flowControl && end !== undefined && socket?.readyState === WebSocket.OPEN)
            socket.send(JSON.stringify({ type: 'ack', cursor: end }))
        }
        if (event.data instanceof ArrayBuffer) terminal.write(new Uint8Array(event.data), written)
        else if (event.data instanceof Blob) {
          void event.data.arrayBuffer().then((value) => {
            if (!disposed) terminal.write(new Uint8Array(value), written)
          })
        }
      }
      socket.onerror = () => {
        if (disposed) return
        setPhase('error')
        setError(t('unavailable'))
      }
      socket.onclose = (event) => {
        if (disposed) return
        setPhase(event.code === 1000 ? 'closed' : 'error')
        setError(event.code === 1000 ? t('closed') : event.reason || t('unavailable'))
      }
    }).catch((reason: unknown) => {
      if (disposed) return
      setPhase('error')
      setError(reason instanceof Error ? reason.message : String(reason))
    })

    return () => {
      disposed = true
      activate.current = () => {}
      observer?.disconnect()
      data.dispose()
      binary.dispose()
      socket?.close(1000, 'Terminal panel closed')
      if (closePath !== undefined) closeTerminal(closePath)
      palette.dispose()
      colors.current = undefined
      terminal.dispose()
    }
  }, [attempt, closeTerminal, connectTerminal, createTerminal, chatId, slot, t])

  useEffect(() => {
    if (host.current === null) return
    const style = getComputedStyle(host.current)
    colors.current?.update(style.getPropertyValue('--dsw-alias-bg-layer-1').trim(), style.getPropertyValue('--dsw-alias-label-primary').trim())
  }, [theme, attempt, closeTerminal, connectTerminal, createTerminal, chatId, slot, t])

  useEffect(() => {
    if (active && phase === 'ready') activate.current()
  }, [active, phase])

  return (
    <div
      id={id}
      className={css.root}
      role="tabpanel"
      hidden={!active}
      data-interactive-terminal=""
      data-terminal-slot={slot}
      data-terminal-device="cpu"
      data-phase={phase}
    >
      <div ref={host} className={css.host} />
      {phase === 'connecting' && <div className={css.status}>{t('connecting')}</div>}
      {(phase === 'error' || phase === 'closed') && (
        <div className={css.failure} role={phase === 'error' ? 'alert' : 'status'}>
          <span>{error}</span>
          <button type="button" onClick={() => { setAttempt(value => value + 1) }}>
            {t(phase === 'closed' ? 'reconnect' : 'retry')}
          </button>
        </div>
      )}
    </div>
  )
}
