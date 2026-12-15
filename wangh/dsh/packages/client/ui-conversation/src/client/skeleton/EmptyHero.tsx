// Hero chrome for the blank-draft phase of ConversationRoot: branded headline,
// glow backdrop, and the workspace row. Pure presentation — the resident
// composer is NOT rendered here (it keeps its own stable tree position in
// ConversationRoot so the textarea survives the hero → composer flip); CSS
// positions it over this shell's glow area during the hero phase.

import { useEffect, useId, useState } from 'react'
import type { ReactNode, Ref } from 'react'
import clsx from 'clsx'
import {
  IconChevronDownOutlineRegular, IconFolderCloseRegular, WangHMark,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import { dshEmbedded, dshEmbeddedLibraryConversation } from '@deepseek-ai/dsh-client-connection/embed'
import { workspaceTitleOf } from '@deepseek-ai/dsh-util-workspace-path'
import type { ConversationContentProps } from '../contract/slots.ts'
import css from './HeroShell.module.css'

/** The owner's locale seat type, passed to hero chrome as a plain prop. */
type HeroTranslate = ConversationContentProps['t']

interface EmbeddedHeroWindow extends Window {
  __DSH_EMBEDDED__?: unknown
  __DSH_MODEL_DESCRIPTION__?: unknown
}

function embeddedModelDescription(): string | undefined {
  if (typeof window === 'undefined') return undefined
  const target = window as EmbeddedHeroWindow
  if (target.__DSH_EMBEDDED__ !== true) return undefined
  const value = target.__DSH_MODEL_DESCRIPTION__
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : undefined
}

/**
 * Basename label for the workspace chip (the shared derivation);
 * separator-only paths echo the raw cwd.
 * @param cwd - workspace directory path (non-empty).
 * @returns chip label.
 */
export function workspaceLabel(cwd: string): string {
  const base = workspaceTitleOf(cwd)
  return base !== '' ? base : cwd
}

/**
 * The workspace chip (folder + label + chevron), always interactive: before
 * the first message the workspace stays switchable — picking another one
 * moves the New Session flow to that workspace's blank session. Without a
 * label the chip renders its placeholder state: closed folder + the
 * folder-selection call to action.
 * @param props.label - chip label (see {@link workspaceLabel}); omitted → placeholder.
 * @param props.menuOpen - menu expansion echo.
 * @param props.onClick - menu toggle.
 * @returns the chip button element.
 */
export function WorkspaceChip({ buttonRef, label, menuOpen = false, disabled = false, onClick, t }: {
  buttonRef?: Ref<HTMLButtonElement>
  label?: string | undefined
  menuOpen?: boolean
  disabled?: boolean
  onClick?: () => void
  t: HeroTranslate
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      className={css.workspace}
      aria-label={t('hero.chooseWorkspace')}
      aria-haspopup="menu"
      aria-expanded={menuOpen}
      disabled={disabled}
      onClick={onClick}
    >
      <IconFolderCloseRegular className={css.folder} size={16} />
      <span className={css.workspaceLabel}>{label ?? t('hero.chooseWorkspace')}</span>
      <IconChevronDownOutlineRegular className={css.chevron} size={12} />
    </button>
  )
}

/**
 * The soft blue backdrop ellipse (figma 313:14109). Rendered by the hero
 * owner (ConversationRoot), not HeroShell, so it can center on the input
 * card; the owner's className supplies all positioning.
 * @param props.className - positioning class from the owner.
 * @returns the blurred-ellipse svg element.
 */
export function HeroGlow({ className }: { className?: string | undefined }) {
  // Stable filter id so multiple hero mounts do not collide in the DOM.
  const glowFilterId = `empty-glow-${useId().replace(/:/g, '')}`
  return (
    <svg className={className} viewBox="0 0 1051 468" fill="none" aria-hidden="true">
      <defs>
        <filter
          id={glowFilterId}
          x="0"
          y="0"
          width="1051"
          height="468"
          filterUnits="userSpaceOnUse"
          colorInterpolationFilters="sRGB"
        >
          <feFlood floodOpacity="0" result="BackgroundImageFix" />
          <feBlend mode="normal" in="SourceGraphic" in2="BackgroundImageFix" result="shape" />
          <feGaussianBlur stdDeviation="50" result="effect1_foregroundBlur" />
        </filter>
      </defs>
      <g filter={`url(#${glowFilterId})`}>
        <ellipse cx="525.5" cy="234" rx="425.5" ry="134" fill="#6187D8" fillOpacity="0.08" />
      </g>
    </svg>
  )
}

/** Hero chrome props. The workspace row rides the InputBar accessory hole, not here. */
export interface HeroShellProps {
  /** The owner's locale seat, passed down as a plain prop. */
  t: HeroTranslate
  /** Authorized renderer for the hero brand-mark and headline slots. */
  renderSlot: ConversationContentProps['renderSlot']
  /** Text shown instead of the default headline and preview badge. */
  headline?: string | undefined
  /**
   * True for the standalone, non-embedded home, whose default headline text passes through the headline slot while
   * the preview badge stays outside it; omitted, the text renders directly.
   */
  standalone?: boolean
  /** Overlay content after the stack (modals). */
  children?: ReactNode
}

/**
 * Render the hero chrome (headline only; no glow, no composer, no workspace
 * row — the glow is the owner's {@link HeroGlow}).
 * @param props - see {@link HeroShellProps}.
 * @returns the centered hero element tree.
 */
export function HeroShell({ t, renderSlot, headline, standalone = false, children }: HeroShellProps) {
  const defaultHeadline = <span>{t('hero.headline')}</span>
  const title = headline ?? (standalone ? renderSlot('conversation.hero.headline', {}, { children: defaultHeadline }) : defaultHeadline)
  const [modelDescription, setModelDescription] = useState(embeddedModelDescription)
  const library = dshEmbeddedLibraryConversation()
  useEffect(() => {
    if (library) return
    const refresh = (): void => { setModelDescription(embeddedModelDescription()) }
    refresh()
    window.addEventListener('wangh:model-metadata', refresh)
    return () => { window.removeEventListener('wangh:model-metadata', refresh) }
  }, [library])
  return (
    <div className={clsx(css.root, library && css.library)}>
      <div className={css.stack}>
        <div className={css.headline}>
          {/* Fixed 34px brand seat leading the headline. */}
          {!library && <span className={css.markHitbox}>
            {dshEmbedded()
              ? <WangHMark size={34} className={css.heroMark} alt={t('hero.modelIconAlt')} />
              : renderSlot('conversation.hero.brand.mark', { size: 34 }, {
                fallback: <WangHMark size={34} className={css.heroMark} alt={t('hero.modelIconAlt')} />,
              })}
          </span>}
          <span className={css.headlineText}>{title}</span>
        </div>
        {!library && <div className={css.body}>
          {modelDescription !== undefined && <div className={css.modelDescription} aria-live="polite">
            {modelDescription}
          </div>}
        </div>}
      </div>
      {children}
    </div>
  )
}
