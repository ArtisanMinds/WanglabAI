/**
 * Outside-pointer dismissal for trigger-owned popovers (jobs list, Cordis
 * panel): while open, pointerdown or keyboard-generated click outside closes it.
 */
import { useEffect } from 'react'
import type { RefObject } from 'react'

/**
 * Close an open popover when a pointerdown lands outside its root element.
 * @param root - element containing both the trigger and the open surface.
 * @param open - whether the surface is showing; false detaches the listener.
 * @param setOpen - state setter invoked with false on an outside pointerdown.
 * @param portal - surface portaled outside the root (a `document.body` dialog)
 * that also counts as inside; omit when the root contains the whole popover.
 */
export function useDismissOnOutsidePointer(
  root: RefObject<HTMLElement | null>,
  open: boolean,
  setOpen: (open: boolean) => void,
  portal?: RefObject<HTMLElement | null>,
): void {
  useEffect(() => {
    if (!open) return
    const closeOutside = (event: Event): void => {
      if (event.target instanceof Node
        && root.current?.contains(event.target) !== true
        && portal?.current?.contains(event.target) !== true) {
        setOpen(false)
      }
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('click', closeOutside)
    return () => { document.removeEventListener('pointerdown', closeOutside); document.removeEventListener('click', closeOutside) }
  }, [root, open, setOpen, portal])
}
