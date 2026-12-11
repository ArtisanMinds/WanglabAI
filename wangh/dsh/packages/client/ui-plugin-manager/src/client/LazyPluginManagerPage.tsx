/** Load the management page after its registered panel is selected. */
import { Component, lazy, Suspense, useState, type ReactNode } from 'react'
import { Button, StateDot } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { PluginManagerPageProps } from './PluginManagerPage.tsx'
import { pluginManagerPageHelpers } from './page-helpers.ts'
import css from './LazyPluginManagerPage.module.css'

const loadPage = () => lazy(async () => ({
  default: (await import('./PluginManagerPage.tsx')).createPluginManagerPage(pluginManagerPageHelpers),
}))
const InitialPage = loadPage()

/** Keep the panel registered when its renderer cannot be downloaded. */
class PageLoadBoundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  override state = { failed: false }

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true }
  }

  override render(): ReactNode {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}

/**
 * Render the selected page with loading, failure, and transport retry states.
 * @param props - Panel state, configuration slots, and management actions.
 * @returns The deferred management page.
 */
export function LazyPluginManagerPage(props: PluginManagerPageProps): ReactNode {
  const [{ Page, attempt }, setLoad] = useState(() => ({ Page: InitialPage, attempt: 0 }))
  return <PageLoadBoundary key={attempt} fallback={
    <div className={css.error} role="alert">
      <span>{props.t('pageLoadFailed')}</span>
      <Button variant="outline" onClick={() => {
        setLoad(current => ({ Page: loadPage(), attempt: current.attempt + 1 }))
      }}>{props.t('retry')}</Button>
    </div>
  }>
    <Suspense fallback={
      <div className={css.loading} role="status" aria-label={props.t('loading')}>
        <StateDot state="ongoing" size={28} />
      </div>
    }>
      <Page {...props} />
    </Suspense>
  </PageLoadBoundary>
}
