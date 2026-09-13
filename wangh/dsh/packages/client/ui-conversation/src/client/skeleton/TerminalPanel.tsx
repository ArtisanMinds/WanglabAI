import { useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { WebLinksAddon } from '@xterm/addon-web-links'
import '@xterm/xterm/css/xterm.css'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { TerminalDockInjected, TerminalSlot } from '../contract/slots.ts'
import { localizeCompactOutcome } from '../locales.ts'
import css from './TerminalPanel.module.css'

type TerminalPanelProps = Pick<
  TerminalDockInjected,
  'createTerminal' | 'connectTerminal' | 'closeTerminal'
> & {
  id: string
  chatId: string
  slot: TerminalSlot
  active: boolean
  t: TranslateNS<'conversation'>
}

export function TerminalPanel({
  id, chatId, slot, active, createTerminal, connectTerminal, closeTerminal, t,
}: TerminalPanelProps) {
  const host = useRef<HTMLDivElement>(null)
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
      setError(t('terminal.unavailable'))
      return
    }

    const styles = getComputedStyle(element)
    const themeToken = (name: string): string => styles.getPropertyValue(name).trim()
    let disposed = false
    let socket: WebSocket | undefined
    let closePath: string | undefined
    const terminal = new Terminal({
      allowTransparency: true,
      convertEol: true,
      cursorBlink: true,
      cursorStyle: 'bar',
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
      fontSize: 12,
      lineHeight: 1.25,
      scrollback: 5000,
      theme: {
        background: themeToken('--dsw-alias-bg-layer-1'),
        foreground: themeToken('--dsw-alias-label-primary'),
        cursor: themeToken('--dsw-alias-state-business-primary'),
        selectionBackground: themeToken('--dsw-alias-interactive-bg-hover-solid'),
      },
    })
    const fit = new FitAddon()
    terminal.loadAddon(fit)
    terminal.loadAddon(new WebLinksAddon())
    terminal.open(element)

    const sendSize = (): void => {
      if (!activeRef.current) return
      try {
        fit.fit()
      } catch {
        return
      }
      if (socket?.readyState === WebSocket.OPEN) {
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
    const data = terminal.onData((value) => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(new TextEncoder().encode(value))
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
        if (typeof event.data === 'string') terminal.write(event.data)
        else if (event.data instanceof ArrayBuffer) terminal.write(new Uint8Array(event.data))
        else if (event.data instanceof Blob) {
          void event.data.arrayBuffer().then((value) => {
            if (!disposed) terminal.write(new Uint8Array(value))
          })
        }
      }
      socket.onerror = () => {
        if (disposed) return
        setPhase('error')
        setError(t('terminal.unavailable'))
      }
      socket.onclose = (event) => {
        if (disposed) return
        setPhase(event.code === 1000 ? 'closed' : 'error')
        setError(event.code === 1000 ? t('terminal.closed') : event.reason || t('terminal.unavailable'))
      }
    }).catch((reason: unknown) => {
      if (disposed) return
      setPhase('error')
      setError(localizeCompactOutcome(reason instanceof Error ? reason.message : String(reason), t))
    })

    return () => {
      disposed = true
      activate.current = () => {}
      observer?.disconnect()
      data.dispose()
      binary.dispose()
      socket?.close(1000, 'Terminal panel closed')
      if (closePath !== undefined) closeTerminal(closePath)
      terminal.dispose()
    }
  }, [attempt, closeTerminal, connectTerminal, createTerminal, chatId, slot, t])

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
      data-phase={phase}
    >
      <div ref={host} className={css.host} />
      {phase === 'connecting' && <div className={css.status}>{t('terminal.connecting')}</div>}
      {(phase === 'error' || phase === 'closed') && (
        <div className={css.failure} role={phase === 'error' ? 'alert' : 'status'}>
          <span>{error}</span>
          <button type="button" onClick={() => { setAttempt(value => value + 1) }}>
            {t(phase === 'closed' ? 'terminal.reconnect' : 'terminal.retry')}
          </button>
        </div>
      )}
    </div>
  )
}
