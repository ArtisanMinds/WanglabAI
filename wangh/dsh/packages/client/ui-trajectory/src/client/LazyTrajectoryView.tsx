/** Defer the trajectory renderer while keeping its registrations synchronous. */
import { Component, lazy, Suspense, useState, type ComponentProps, type ReactNode } from 'react'
import { Button, StateDot } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { TrajectoryView } from './TrajectoryView.tsx'
import css from './LazyTrajectoryView.module.css'

const loadTrajectoryView = () => lazy(async () => ({ default: (await import('./TrajectoryView.tsx')).TrajectoryView }))
const InitialTrajectoryView = loadTrajectoryView()

/** Contain chunk failures without retiring the conversation view registration. */
class ViewLoadBoundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  override state = { failed: false }

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true }
  }

  override render(): ReactNode {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}

/**
 * Keep the conversation header available while the package-local view chunk loads.
 * @param props - The registered trajectory view's derived props.
 * @returns The deferred renderer with the shared loading indicator.
 */
export function LazyTrajectoryView(props: ComponentProps<typeof TrajectoryView>): ReactNode {
  const [{ View, attempt }, setLoad] = useState(() => ({ View: InitialTrajectoryView, attempt: 0 }))
  return <ViewLoadBoundary key={attempt} fallback={
    <div className={css.error} role="alert">
      <span>{props.t('view.loadFailed')}</span>
      <Button variant="outline" onClick={() => {
        // React.lazy remembers rejection; the existing module loader permits a new request.
        setLoad(current => ({ View: loadTrajectoryView(), attempt: current.attempt + 1 }))
      }}>{props.t('details.retry')}</Button>
    </div>
  }>
    <Suspense fallback={
      <div className={css.loading} role="status" aria-label={props.t('history.loadingTrajectory')}>
        <StateDot state="ongoing" size={28} />
      </div>
    }>
      <View {...props} />
    </Suspense>
  </ViewLoadBoundary>
}
