/** Share active resource reads; completed mutable files remain owned by the view's revision cache. */
interface ReadEntry<T> {
  controller: AbortController
  promise: Promise<T>
  readers: number
}

/** Per-runtime request cache with independent consumer cancellation. */
export class SharedReads<T> {
  private readonly pending = new Map<string, ReadEntry<T>>()

  /**
   * Join one active read of an authorized resource.
   * @param key - session and resource address.
   * @param load - transport cancelled when the last reader leaves.
   * @param signal - this reader's lifetime.
   * @returns the shared result, or this reader's cancellation.
   */
  read(key: string, load: (signal: AbortSignal) => Promise<T>, signal?: AbortSignal): Promise<T> {
    if (signal?.aborted) return Promise.reject(signal.reason)
    let entry = this.pending.get(key)
    if (entry === undefined) {
      const controller = new AbortController()
      const promise = Promise.resolve().then(() => {
        controller.signal.throwIfAborted()
        return load(controller.signal)
      })
      entry = { controller, promise, readers: 0 }
      this.pending.set(key, entry)
      const current = entry
      const forget = (): void => {
        if (this.pending.get(key) === current) this.pending.delete(key)
      }
      void promise.then(forget, forget)
    }
    const current = entry
    current.readers += 1
    return new Promise<T>((resolve, reject) => {
      let settled = false
      const release = (): boolean => {
        if (settled) return false
        settled = true
        signal?.removeEventListener('abort', abort)
        current.controller.signal.removeEventListener('abort', abort)
        current.readers -= 1
        if (current.readers === 0) {
          if (this.pending.get(key) === current) this.pending.delete(key)
          current.controller.abort()
        }
        return true
      }
      const abort = (): void => {
        if (release()) reject(signal?.aborted ? signal.reason : current.controller.signal.reason)
      }
      signal?.addEventListener('abort', abort, { once: true })
      current.controller.signal.addEventListener('abort', abort, { once: true })
      void current.promise.then(
        value => { if (release()) resolve(value) },
        error => { if (release()) reject(error) },
      )
    })
  }

  /** Cancel reads whose connection or owning runtime has ended. */
  clear(): void {
    for (const entry of this.pending.values()) entry.controller.abort()
    this.pending.clear()
  }
}
