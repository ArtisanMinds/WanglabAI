/**
 * Untrusted assistant-Markdown renderer over the direct mdast pipeline:
 * `parse.ts` grammars, the incremental streaming parser, and `render.tsx`.
 * While a message streams, all but the trailing two blocks freeze as cached
 * React elements and only the source tail behind them re-parses per chunk,
 * so per-chunk work tracks the tail size instead of the whole reply. Frozen
 * blocks keep their source-offset keys when they cross the freeze boundary,
 * so React reconciles instead of remounting. Known deviation while
 * streaming: a reference-style link or footnote whose definition sits on the
 * other side of the freeze boundary renders literally until the settled
 * full parse self-heals it.
 */

import { isValidElement, memo, useMemo, useRef } from 'react'
import type { ReactNode } from 'react'
import { IncrementalMarkdownParser } from './incremental.ts'
import { parseGfmWithMath } from './parse.ts'
import {
  collectReferenceTargets, createReferenceTargets, renderBlocks, renderFootnoteSection,
  wrapBlockChildren,
} from './render.tsx'
import type { MarkdownCodeLabels, MarkdownCodePreferences, MarkdownFileMentions, MarkdownMediaActions, MarkdownRenderContext, ReferenceTargets } from './render.tsx'
import 'katex/dist/katex.min.css'
import css from './MarkdownText.module.css'

export type { MarkdownCodeLabels, MarkdownFileMentions } from './render.tsx'

/** One settled full render: parse with math, resolve references, append the footnote section. */
function renderSettled(
  text: string,
  codeLabels: MarkdownCodeLabels | undefined,
  fileMentions: MarkdownFileMentions | undefined,
  codePreferences: MarkdownCodePreferences | undefined,
  mediaActions: MarkdownMediaActions | undefined,
  onTextChange: ((text: string) => Promise<void>) | undefined,
): ReactNode[] {
  const root = parseGfmWithMath(text)
  const targets = createReferenceTargets()
  collectReferenceTargets(root.children, targets)
  const context: MarkdownRenderContext = {
    streaming: false,
    codeLabels,
    codePreferences,
    mediaActions,
    fileMentions,
    source: text,
    onTextChange,
    targets,
    footnoteOrder: [],
    footnoteCounts: new Map(),
  }
  const blocks = wrapBlockChildren(
    renderBlocks(root.children.map((node, index) => ({ node, key: node.position?.start.offset ?? -(index + 1) })), context),
    false,
  )
  const section = renderFootnoteSection(context)
  return section === null ? blocks : [...blocks, '\n', section]
}

/** Render one compact line through the same safe inline-node projection. */
function renderInline(text: string, streaming: boolean): ReactNode[] {
  const root = parseGfmWithMath(text)
  const first = root.children[0]
  if (first === undefined || (first.type !== 'paragraph' && first.type !== 'heading')) return [text]
  const targets = createReferenceTargets()
  collectReferenceTargets(root.children, targets)
  const rendered = renderBlocks([{ node: first, key: 0 }], {
    streaming,
    codeLabels: undefined,
    fileMentions: undefined,
    targets,
    footnoteOrder: [],
    footnoteCounts: new Map(),
  })[0]
  return isValidElement<{ children?: ReactNode }>(rendered)
    ? [rendered.props.children]
    : [text]
}

/**
 * Streaming render state for one growing message: the incremental parser,
 * the frozen blocks' cached elements, and the reference/footnote state their
 * rendering consumed (footnote numbering assigned to frozen references is
 * final, so the tail continues from a copy of it each frame).
 */
class StreamingRenderer {
  private readonly parser = new IncrementalMarkdownParser(parseGfmWithMath)
  private generation = -1
  private frozenCount = 0
  private frozenElements: ReactNode[] = []
  private frozenTargets: ReferenceTargets = createReferenceTargets()
  private frozenFootnoteOrder: string[] = []
  private frozenFootnoteCounts = new Map<string, number>()
  private lastText: string | null = null
  private lastRendered: ReactNode[] = []

  /** @param codeLabels - Fence copy labels baked into cached elements; the owner replaces the renderer when they change. */
  constructor(
    private readonly codeLabels: MarkdownCodeLabels | undefined,
    private readonly codePreferences: MarkdownCodePreferences | undefined,
    private readonly mediaActions: MarkdownMediaActions | undefined,
  ) {}

  /**
   * Render the current accumulated text. Idempotent per text value, so React
   * may re-execute the calling render freely.
   * @param text - The full accumulated markdown source.
   * @returns Frozen elements, re-rendered tail, and the footnote section.
   */
  render(text: string): ReactNode[] {
    if (text === this.lastText) return this.lastRendered
    const { frozen, tail, generation } = this.parser.update(text)
    if (generation !== this.generation) {
      this.generation = generation
      this.frozenCount = 0
      this.frozenElements = []
      this.frozenTargets = createReferenceTargets()
      this.frozenFootnoteOrder = []
      this.frozenFootnoteCounts = new Map()
    }
    const newlyFrozen = frozen.slice(this.frozenCount)
    collectReferenceTargets(newlyFrozen.map(block => block.node), this.frozenTargets)
    // Targets visible this frame: everything frozen so far plus the current
    // tail parse — a newly frozen block's references resolved against the
    // same parse tree its definitions came from.
    const frameTargets: ReferenceTargets = {
      definitions: new Map(this.frozenTargets.definitions),
      footnotes: new Map(this.frozenTargets.footnotes),
    }
    collectReferenceTargets(tail.map(block => block.node), frameTargets)
    if (newlyFrozen.length > 0) {
      const frozenContext: MarkdownRenderContext = {
        streaming: true,
        codeLabels: this.codeLabels,
        codePreferences: this.codePreferences,
        mediaActions: this.mediaActions,
        fileMentions: undefined,
        targets: frameTargets,
        footnoteOrder: this.frozenFootnoteOrder,
        footnoteCounts: this.frozenFootnoteCounts,
      }
      // Separator newlines are cached alongside the elements so the
      // assembled children match the settled pipeline's block wrapping.
      const batch = [...this.frozenElements]
      for (const element of renderBlocks(newlyFrozen, frozenContext)) {
        if (batch.length > 0) batch.push('\n')
        batch.push(element)
      }
      this.frozenElements = batch
      this.frozenCount = frozen.length
    }
    const tailContext: MarkdownRenderContext = {
      streaming: true,
      codeLabels: this.codeLabels,
      codePreferences: this.codePreferences,
      mediaActions: this.mediaActions,
      fileMentions: undefined,
      targets: frameTargets,
      footnoteOrder: [...this.frozenFootnoteOrder],
      footnoteCounts: new Map(this.frozenFootnoteCounts),
    }
    const children = [...this.frozenElements]
    for (const element of renderBlocks(tail, tailContext)) {
      if (children.length > 0) children.push('\n')
      children.push(element)
    }
    const section = renderFootnoteSection(tailContext)
    if (section !== null) children.push('\n', section)
    this.lastText = text
    this.lastRendered = children
    return this.lastRendered
  }
}

/**
 * Render untrusted assistant-authored Markdown as semantic React elements.
 * @param props - Markdown source text preserved by the session projection;
 * `streaming` parses and highlights fences incrementally; completed TeX renders
 * immediately while unfinished display fences retain their source. `codeLabels`
 * forwards localized copy-button labels to fence CodeBlocks — pass a
 * reference-stable object (memoized per locale revision), because a new
 * identity discards the streaming render cache mid-message. `fileMentions`
 * links inline-code tokens its resolver recognizes as real files; this is
 * the single streaming gate — it applies to settled renders only, because a
 * streaming message's vocabulary is not final and frozen cached elements
 * must not bake in handlers that could go stale.
 * @returns A GFM document with TeX math rendered through KaTeX; raw HTML,
 * unsafe protocols, and local links without an owner preview are disabled.
 * Settled local-file links use `mediaActions.openFile`, independently of the
 * current turn's produced files. HTTP(S) and host file-content images render
 * directly; media actions open host previews.
 */
export const MarkdownText = memo(function MarkdownText({
  text, streaming = false, inline = false, codeLabels, codePreferences, fileMentions, mediaActions, onTextChange,
}: {
  text: string
  streaming?: boolean
  /** Render one compact line without block wrappers, for disclosure summaries. */
  inline?: boolean
  codeLabels?: MarkdownCodeLabels | undefined
  codePreferences?: MarkdownCodePreferences | undefined
  fileMentions?: MarkdownFileMentions | undefined
  mediaActions?: MarkdownMediaActions | undefined
  /** Save an explicit code edit as updated Markdown; never called while streaming. */
  onTextChange?: ((text: string) => Promise<void>) | undefined
}) {
  const streamRef = useRef<StreamingRenderer | null>(null)
  const streamLabelsRef = useRef<MarkdownCodeLabels | undefined>(codeLabels)
  const streamPreferencesRef = useRef<MarkdownCodePreferences | undefined>(codePreferences)
  const streamMediaRef = useRef(mediaActions)
  const children = useMemo(() => {
    if (inline) {
      streamRef.current = null
      return renderInline(text, streaming)
    }
    if (!streaming) {
      streamRef.current = null
      return renderSettled(text, codeLabels, fileMentions, codePreferences, mediaActions, onTextChange)
    }
    if (streamRef.current === null
      || streamLabelsRef.current !== codeLabels
      || streamPreferencesRef.current !== codePreferences
      || streamMediaRef.current !== mediaActions) {
      streamRef.current = new StreamingRenderer(codeLabels, codePreferences, mediaActions)
      streamLabelsRef.current = codeLabels
      streamPreferencesRef.current = codePreferences
      streamMediaRef.current = mediaActions
    }
    return streamRef.current.render(text)
  }, [text, streaming, inline, codeLabels, codePreferences, fileMentions, mediaActions, onTextChange])
  return inline
    ? <span className={css.markdownInline}>{children}</span>
    : <div className={css.markdown}>{children}</div>
})
