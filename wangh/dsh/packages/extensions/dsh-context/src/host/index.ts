import type { Context } from '@deepseek-ai/cordis'
import { createContextActivityDefinition } from './activity'
import { watchAttachmentChannel } from './attachment'
import { createToolAttribution } from './attribution'
import { makeColdReadGate } from './coldRead'
import { watchCommandPageChannel } from './commandPages'
import { Config, historyBounds, RECENT_SHADOW_BYTES, recentBounds, resolveBounds } from './config'
import { createColdTimelineStates } from './coldTimeline'
import { watchDetailChannel, createDetailGate, type DetailChannelGate } from './detail'
import { watchDeltaChannel } from './delta'
import { DetailShadow } from './detailShadow'
import type { TimelineState } from './foldState'
import { observeOf, type ObserveSession } from './postRoute'
import { createFallbackActivityDefinition, createFallbackHeadersDefinition, createFallbackTimelineDefinition } from './fallback'
import { watchFactsChannel } from './facts'
import { watchHistoryChannel } from './history'
import { watchHeadsChannel } from './headsRoute'
import { createContextHeadersDefinition } from './headers'
import { watchStepIdentity } from './stepIdentity'
import { createContextTimelineDefinition } from './timeline'
import { detectHarnessVersion } from './version'
import { meetsBaseline } from '../shared/version'
import { startFoldWorkerChannel } from './foldWorker'

export const name = 'dsh-context'

export const inject = ['sessionProjections']

export { Config } from './config'
export function apply(ctx: Context, config: Config): void {
  const coldReads = makeColdReadGate()
  const harnessVersion = detectHarnessVersion(ctx)
  watchAttachmentChannel(ctx, coldReads)
  if (harnessVersion !== undefined && !meetsBaseline(harnessVersion)) {
    ctx.sessionProjections.register(createFallbackTimelineDefinition(harnessVersion) as never)
    ctx.sessionProjections.register(createFallbackHeadersDefinition() as never)
    ctx.sessionProjections.register(createFallbackActivityDefinition() as never)
    return
  }
  const attribution = createToolAttribution(ctx, harnessVersion)
  watchStepIdentity(ctx)
  const gate = createDetailGate(ctx)
  const bounds = resolveBounds(config)
  const observe = (): ObserveSession | undefined => observeOf(ctx)
  const shadow = new DetailShadow(ctx, historyBounds(bounds), coldReads, observe)
  const recentShadow = new DetailShadow(ctx, recentBounds(bounds), coldReads, observe, undefined, RECENT_SHADOW_BYTES)
  watchDetailChannel(ctx, bounds, coldReads, gate, shadow)
  const deltaGate: DetailChannelGate = { ...gate, live: false }
  const ownerOf = attribution.ownerOf.bind(attribution)
  const coldStates = createColdTimelineStates(ctx, bounds, { coldReads, resolve: ownerOf })
  watchDeltaChannel(ctx, bounds, coldReads, deltaGate, shadow, ownerOf, coldStates)
  const detailStateOf = shadow.stateOf.bind(shadow)
  const recentStateOf = recentShadow.stateOf.bind(recentShadow)
  watchFactsChannel(ctx, bounds, { gates: gate, coldStates, detailState: detailStateOf, recentState: recentStateOf })
  watchHistoryChannel(ctx, bounds, { coldReads, detailState: detailStateOf })
  watchCommandPageChannel(ctx, resolveBounds(config), coldReads)
  watchHeadsChannel(ctx, { bounds, coldReads })
  gate.retain('contextTimeline', ctx.sessionProjections.register(createContextTimelineDefinition(config, () => gate.live)))
  gate.retain('contextHeaders', ctx.sessionProjections.register(createContextHeadersDefinition(name => attribution.ownerOf(name))))
  gate.retain('contextActivity', ctx.sessionProjections.register(createContextActivityDefinition()))
}

export { startFoldWorkerChannel }

export type { Category, ContextEventRecord, RequestRecord, Snapshot, ContextTimeline, SurfaceNode } from '../shared/types'
export type { ActivityDay, ContextActivity, ContextHeaders, HeaderRecord, HeaderTool, ContextTimelineDetail, TimelineCounts, TimelineLast } from '../shared/types'
export type { PlatformBalance, PlatformBalanceEntry, SkillInfo } from '../shared/types'
export type { ActivityState } from './activity'
export type { TimelineState } from './foldState'
export type { HeadersState } from './headers'
