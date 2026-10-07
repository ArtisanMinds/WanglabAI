/** Bind independent disclosure state to a Chat seat's reset source. */
import { useCallback, useState, useSyncExternalStore } from 'react'
import type { ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import type { UseDisclosure } from '../contract/slots.ts'

/**
 * Own one initially collapsed disclosure without an external subscription.
 * @param version - reset generation; unchanged generations retain local open state.
 * @returns the open state, an explicit setter, and a toggle action.
 */
function useDisclosureState(version = 0, defaultExpanded = false): ReturnType<UseDisclosure> {
  const [choice, setChoice] = useState<{ version: number; defaultExpanded: boolean; open: boolean } | null>(null)
  const expanded = choice?.version === version && choice.defaultExpanded === defaultExpanded
    ? choice.open : defaultExpanded
  const setExpanded = useCallback((open: boolean) => {
    setChoice({ version, defaultExpanded, open })
  }, [version, defaultExpanded])
  const toggle = useCallback(() => {
    setChoice(previous => ({ version, defaultExpanded,
      open: !(previous?.version === version && previous.defaultExpanded === defaultExpanded ? previous.open : defaultExpanded),
    }))
  }, [version, defaultExpanded])
  return { expanded, setExpanded, toggle }
}

/** Local disclosure uses the same public contract, with no configured default. */
export const useDisclosure: UseDisclosure = () => useDisclosureState()

/**
 * Bind a Hook without subscribing until a component calls it.
 * @param reset - stable source whose version advances when the seat is hidden by its Turn.
 * @returns a Hook with independent open state for each invocation.
 */
export function bindDisclosure(reset: ObservableSnapshot<number>, defaults?: ObservableSnapshot<boolean>): UseDisclosure {
  const subscribe = (listener: () => void) => reset.subscribe(listener)
  const getSnapshot = () => reset.getSnapshot()
  const subscribeDefaults = (listener: () => void) => defaults?.subscribe(listener) ?? (() => {})
  const getDefaults = () => defaults?.getSnapshot() ?? false
  return function useBoundDisclosure(useConfiguredDefault = true) {
    const version = useSyncExternalStore(subscribe, getSnapshot)
    const defaultExpanded = useSyncExternalStore(subscribeDefaults, getDefaults)
    return useDisclosureState(version, useConfiguredDefault && defaultExpanded)
  }
}
