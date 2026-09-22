/** Visibility-aware display scheduling, adapted from LiveAgent's documentVisibility utility. */

/**
 * Refresh a display clock only while the page is visible, catching up from its
 * absolute timestamp on return. This never pauses session or billing work.
 * @param tick - display refresh; false permanently stops this clock.
 * @param intervalMs - visible-page refresh interval.
 * @returns disposer for the timer and visibility listener.
 */
export function startVisibleTimer(tick: () => boolean | void, intervalMs: number): () => void {
  let timer: ReturnType<typeof setInterval> | undefined
  let finished = false
  const stop = (): void => {
    if (timer !== undefined) clearInterval(timer)
    timer = undefined
  }
  const refresh = (): void => {
    if (tick() === false) { finished = true; stop() }
  }
  const sync = (): void => {
    stop()
    if (document.hidden || finished) return
    refresh()
    if (!finished) timer = setInterval(refresh, intervalMs)
  }
  document.addEventListener('visibilitychange', sync)
  sync()
  return () => {
    stop()
    document.removeEventListener('visibilitychange', sync)
  }
}
