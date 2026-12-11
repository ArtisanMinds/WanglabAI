import { createElement as h, useSyncExternalStore } from 'react'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { MenuItemButton, Modal } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { DICTS } from './i18n'
import { registerContextCommand } from './command'
import { makeContextModal } from './components/contextModal'
import { makeContextSection } from './components/contextPanel'
import { resetSessionWarm } from './prefetch'
import { disposeRetention } from './retention'
import { resetTimelineDetailStores } from './timelineSource'
import { clearAttachmentPaths } from './attachmentSource'
import { makePluginConfigCard } from './components/settingsCard'
import { modalStoreOf } from './modalStore'
import { CONTEXT_VIEW_ID, entrySeated, type ClientCtx } from './services'
import { attachEmbeddedContextSettings, createContextSettings, type ConfigFormsFace, type SettingsField } from './settings'
import { makeContextView } from './components/contextView'
import { makeContextJumpButton } from './components/contextJump'
import { makeAgentHeads } from './agentHeads'
import { watchHistoryFaces } from './historyPage'
import { watchPlacement } from './placement'
import { watchGate } from './toggleGate'
import { watchSidebarContextTab } from './sidebar'
import { makeViewKit } from './viewkit'
import { IconSettings } from './primitives'

import './styles/tailwind.css'
import './styles/base.css'
import './styles/stats.css'
import './styles/jump.css'
import './styles/settings.css'
import './styles/stackedBar.css'
import './styles/timelineChart.css'
import './styles/timelineMilestone.css'
import './styles/requestDetail.css'
import './styles/events.css'
import './styles/fileCard.css'
import './styles/commandPanel.css'
import './styles/modal.css'
import './styles/browser.css'
import './styles/detailSections.css'
import './styles/attachments.css'
import './styles/agentGraph.css'
import './styles/contextPanel.css'

const NS = 'dsh-context'

const JUMP_SLOT = 'conversation.chat.assistant-actions'
const JUMP_ID = 'context-jump'

function apply(ctx: ClientCtx): void {
  if (entrySeated(ctx, JUMP_SLOT, JUMP_ID)) return
  ctx.effect(() => {
    return ctx.locale.register(NS, DICTS)
  }, 'dsh-context: dictionaries')
  const t = ctx.locale.bind(NS)

  const kit = makeViewKit(t, ctx.locale)
  ctx.effect(() => () => {
    resetSessionWarm()
    resetTimelineDetailStores()
    clearAttachmentPaths()
    disposeRetention()
  }, 'dsh-context: warm-up timers')
  watchHistoryFaces(ctx)
  const settings = createContextSettings()
  const embedded = (globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ === true
  if (embedded) ctx.effect(() => attachEmbeddedContextSettings(settings), 'dsh-context: account preferences')
  const heads = makeAgentHeads()
  const ContextView = makeContextView(ctx, kit, settings, heads)
  ctx.effect(() => watchPlacement(settings, {
    tab: () => ctx.slots.inject('conversation.view', () => ctx.slots.register(
      { name: 'conversation.view', id: CONTEXT_VIEW_ID, order: 20, locale: NS, label: () => t('tab.context') },
      props => h(ContextView, props),
    )),
    sidebar: () => watchSidebarContextTab(ctx, ContextView, t, NS),
  }), 'dsh-context: placement')

  const ContextJump = makeContextJumpButton(ctx, kit, settings)
  ctx.slots.inject(JUMP_SLOT, () => {
    return ctx.slots.register(
      { name: JUMP_SLOT, id: JUMP_ID, order: 20, locale: NS },
      props => h(ContextJump, props),
    )
  })

  const installSection = (): (() => void) => {
    try {
      const ContextSection = makeContextSection(ctx, kit)
      const dispose = ctx.slots.inject('conversation.session.panel.section', () => {
        try {
          return ctx.slots.register(
            { name: 'conversation.session.panel.section', id: 'dsh-context', order: 10, locale: NS, label: () => t('tab.context') },
            props => h(ContextSection, props),
          )
        } catch {
          return () => {}
        }
      })
      return typeof dispose === 'function' ? dispose as () => void : () => {}
    } catch {
      return () => {}
    }
  }
  ctx.effect(() => watchGate(
    settings.store,
    () => settings.sessionPanelCard() === 'show',
    () => [installSection()],
  ), 'dsh-context: session panel card')

  registerContextCommand(ctx, kit)
  const ContextModal = makeContextModal(ctx, kit, settings)
  ctx.slots.inject('conversation.input.overlay', () => {
    return ctx.slots.register(
      { name: 'conversation.input.overlay',
        id: 'context-modal',
        order: 10,
        locale: NS,
        inject: (sessionId = '') => ({ hooks: { contextModal: modalStoreOf(sessionId) }, warm: true }) },
      props => h(ContextModal, props),
    )
  })

  const cardFace = (): {
    hooks: { contextSettings: typeof settings.store }
    set: (field: SettingsField, value: string) => void
  } => ({
    hooks: { contextSettings: settings.store },
    set: (field, value) => { settings.set(field, value) },
  })

  const settingsOpen = createSnapshotStore(false)
  const PluginConfigCard = makePluginConfigCard(kit)
  ctx.slots.inject('conversation.session.header.views.actions', () => ctx.slots.register({
    name: 'conversation.session.header.views.actions', id: NS, locale: NS,
  }, props => h(MenuItemButton, {
    icon: h(IconSettings, { size: 16 }),
    onSelect: () => { (props.onDismiss as () => void)(); settingsOpen.set(true) },
    children: `${t('tab.context')} · ${t('plugin.settings')}`,
  })))
  ctx.slots.inject('shell.overlay', () => ctx.slots.register({
    name: 'shell.overlay', id: NS, locale: NS, inject: cardFace,
  }, props => {
    const open = useSyncExternalStore(settingsOpen.subscribe, settingsOpen.getSnapshot)
    return h(Modal, { open, onClose: () => { settingsOpen.set(false) }, title: `${t('tab.context')} · ${t('plugin.settings')}`,
      closeLabel: t('cmd.close'), children: h(PluginConfigCard, props as unknown as Parameters<typeof PluginConfigCard>[0]) })
  }))

  ctx.inject(['configForms'], (raw) => {
    const c = raw as ClientCtx & { configForms?: ConfigFormsFace }
    const forms = c.configForms
    if (forms === undefined || typeof forms.get !== 'function' || typeof forms.whileServed !== 'function') return
    if (!embedded) c.effect(() => settings.attach(forms.get(NS)), 'dsh-context: config forms')
    c.effect(() => forms.whileServed([NS], () => {
      return c.slots.inject('plugins.bundle.config', () => {
        return c.slots.register(
          { name: 'plugins.bundle.config', key: NS, locale: NS, inject: cardFace },
          props => h(PluginConfigCard, props as unknown as Parameters<typeof PluginConfigCard>[0]),
        )
      }) as () => void
    }), 'dsh-context: plugins-page card')
  })
}

export const name = 'dsh-context'
export const inject = ['slots', 'locale']
export { apply }
