/** Managed Chrome viewer, adapted from OpenWebUI's ChromeBrowser.svelte JPEG transport. */
import css from '../view/Browser.module.css'

interface ChromeState {
  readonly url: string
  readonly title: string
  readonly canGoBack: boolean
  readonly canGoForward: boolean
  readonly error?: string
}

const modifiers = (event: MouseEvent | KeyboardEvent): number =>
  (event.altKey ? 1 : 0) | (event.ctrlKey ? 2 : 0) | (event.metaKey ? 4 : 0) | (event.shiftKey ? 8 : 0)

export class ChromeStream {
  private readonly surface = document.createElement('div')
  private readonly frame = document.createElement('img')
  private readonly input = document.createElement('textarea')
  private readonly observer: ResizeObserver
  private readonly url: URL
  private socket: WebSocket | undefined
  private retry: ReturnType<typeof setTimeout> | undefined
  private timeout: ReturnType<typeof setTimeout> | undefined
  private attempts = 0
  private width = 1024
  private height = 768
  private disposed = false
  private navigation: Record<string, unknown> | undefined

  constructor(host: HTMLElement, path: string, private visible: boolean,
    private readonly onState: (state: ChromeState) => void, private readonly onFailure: () => void) {
    this.url = new URL(path, window.location.origin)
    this.url.protocol = this.url.protocol === 'https:' ? 'wss:' : 'ws:'
    this.surface.className = css.chromeSurface as string
    this.surface.dataset.sidebarBrowserFrame = 'chrome'
    this.frame.alt = ''
    this.frame.draggable = false
    this.input.className = css.chromeInput as string
    this.input.setAttribute('aria-label', host.getAttribute('aria-label') ?? 'Browser')
    this.surface.append(this.frame, this.input)
    host.append(this.surface)
    this.surface.addEventListener('pointerdown', () => { this.input.focus({ preventScroll: true }) })
    this.surface.addEventListener('mousedown', event => { this.mouse(event, 'mousePressed') })
    this.surface.addEventListener('mouseup', event => { this.mouse(event, 'mouseReleased') })
    this.surface.addEventListener('mousemove', event => { this.mouse(event, 'mouseMoved') })
    this.surface.addEventListener('wheel', event => { this.mouse(event, 'mouseWheel', { deltaX: event.deltaX, deltaY: event.deltaY }) }, { passive: false })
    this.surface.addEventListener('contextmenu', event => { event.preventDefault() })
    this.input.addEventListener('keydown', event => { this.key(event, 'keyDown') })
    this.input.addEventListener('keyup', event => { this.key(event, 'keyUp') })
    this.input.addEventListener('compositionend', event => {
      this.command('paste', { text: event.data })
      this.input.value = ''
    })
    this.input.addEventListener('paste', event => {
      event.preventDefault()
      this.command('paste', { text: event.clipboardData?.getData('text/plain') ?? '' })
    })
    this.observer = new ResizeObserver(() => { this.resize() })
    this.observer.observe(this.surface)
    if (visible) this.connect()
  }

  command(type: string, values: Record<string, unknown> = {}): void {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({ type, ...values }))
    else if (type === 'navigate') this.navigation = values
  }

  setVisible(visible: boolean): void {
    if (visible === this.visible) return
    this.visible = visible
    if (visible) this.connect()
    else this.disconnect()
  }

  dispose(): void {
    this.disposed = true
    this.disconnect()
    this.observer.disconnect()
    this.surface.remove()
  }

  private connect(): void {
    if (!this.visible || this.disposed || this.socket !== undefined) return
    const channel = new WebSocket(this.url)
    this.socket = channel
    this.timeout = setTimeout(() => { channel.close() }, 15000)
    channel.onopen = () => {
      if (this.socket !== channel) return
      this.command('visibility', { visible: true })
      this.resize()
      if (this.navigation !== undefined) {
        this.command('navigate', this.navigation)
        this.navigation = undefined
      }
    }
    channel.onmessage = event => {
      if (this.socket !== channel || typeof event.data !== 'string') return
      const message = JSON.parse(event.data) as ChromeState & { type: string; data?: string; width?: number; height?: number }
      if (message.type === 'state') this.onState(message)
      if (message.type !== 'frame' || message.data === undefined) return
      clearTimeout(this.timeout)
      this.attempts = 0
      this.frame.src = `data:image/jpeg;base64,${message.data}`
      this.frame.width = message.width ?? this.width
      this.frame.height = message.height ?? this.height
    }
    channel.onclose = event => {
      if (this.socket !== channel) return
      this.socket = undefined
      clearTimeout(this.timeout)
      if ((event.code >= 4000 && event.code < 5000) || ++this.attempts >= 3) this.onFailure()
      else this.retry = setTimeout(() => { this.connect() }, 1000)
    }
  }

  private disconnect(): void {
    clearTimeout(this.retry)
    clearTimeout(this.timeout)
    this.command('visibility', { visible: false })
    const channel = this.socket
    this.socket = undefined
    channel?.close()
    this.attempts = 0
  }

  private resize(): void {
    const bounds = this.surface.getBoundingClientRect()
    if (!bounds.width || !bounds.height) return
    this.width = Math.min(2560, Math.max(240, Math.round(bounds.width)))
    this.height = Math.min(2160, Math.max(200, Math.round(bounds.height)))
    this.command('viewport', { width: this.width, height: this.height })
  }

  private mouse(event: MouseEvent, type: string, extra: Record<string, number> = {}): void {
    const box = this.frame.getBoundingClientRect()
    if (!box.width || !box.height) return
    if (type !== 'mouseMoved') event.preventDefault()
    this.command('mouse', {
      event: type,
      x: Math.max(0, Math.min(this.frame.width, ((event.clientX - box.left) * this.frame.width) / box.width)),
      y: Math.max(0, Math.min(this.frame.height, ((event.clientY - box.top) * this.frame.height) / box.height)),
      button: ['left', 'middle', 'right'][event.button] ?? 'none', buttons: event.buttons,
      clickCount: type === 'mouseMoved' ? 0 : event.detail || 1,
      modifiers: modifiers(event), ...extra,
    })
  }

  private key(event: KeyboardEvent, type: string): void {
    if (event.isComposing || event.keyCode === 229 || event.key === 'Dead') return
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'v') return
    event.preventDefault()
    event.stopPropagation()
    const editing = (event.ctrlKey || event.metaKey) &&
      ({ a: 'selectAll', c: 'copy', x: 'cut', z: event.shiftKey ? 'redo' : 'undo' } as Record<string, string>)[event.key.toLowerCase()]
    const text = event.key === 'Enter' ? '\r' : event.key
    this.command('key', {
      event: type, key: event.key, code: event.code, windowsVirtualKeyCode: event.keyCode,
      modifiers: modifiers(event), ...(editing ? { commands: [editing] } : {}),
      text: type === 'keyDown' && text.length === 1 && !event.ctrlKey && !event.metaKey ? text : undefined,
    })
  }
}
