/** Shared Markdown grammars; streaming and settled messages use the same math nodes. */

import type { Code, Root } from 'mdast'
import { recoverLocalImages } from './local-image-syntax.ts'
import { fromMarkdown } from 'mdast-util-from-markdown'
import type { Extension, Handle } from 'mdast-util-from-markdown'
import { gfmFromMarkdown } from 'mdast-util-gfm'
import { mathFromMarkdown } from 'mdast-util-math'
import type { InlineMath, Math } from 'mdast-util-math'
import { gfm } from 'micromark-extension-gfm'
import { math as streamingMath } from 'micromark-extension-math'
import { math as settledMath, mathFromMarkdown as settledMathFromMarkdown } from './math.ts'
import { cjkFriendlyStrong } from './cjkFriendlyStrong.ts'
import { mathCompatibility } from './mathCompatibility.ts'
import { windowsPathDestinations } from './windows-path-destinations.ts'

interface MathPresentationData {
  mathSource?: string
  mathDisplay?: boolean
  mathPending?: boolean
}

declare module 'mdast-util-math' {
  interface MathData extends MathPresentationData {}
  interface InlineMathData extends MathPresentationData {}
}

declare module 'mdast' {
  interface CodeData {
    /** A parser-confirmed closing fence permits math preview before the reply finishes. */
    mathFenceClosed?: boolean
  }
}

const gfmSyntax = [gfm({ singleTilde: false }), cjkFriendlyStrong()]
const gfmNodes = gfmFromMarkdown()
const mathNodes = mathFromMarkdown()
const exitMathFlowFence = mathNodes.exit?.['mathFlowFence'] as Handle
const exitMathFlow = mathNodes.exit?.['mathFlow'] as Handle
const exitMathText = mathNodes.exit?.['mathText'] as Handle

// Read completion from the parser's fences, including inside lists/quotes.
// An unfinished display block must stay one block across streaming chunks.
const mathPresentation: Extension = {
  ...mathNodes,
  exit: {
    ...mathNodes.exit,
    codeFencedFence() {
      // Reuse mdast-util-from-markdown's fence handler and record closure in
      // the same pass; source offsets for code editing remain unchanged.
      if (this.data.flowCodeInside) {
        const node = this.stack.findLast(entry => entry.type === 'code') as Code
        if (node.lang === 'math') node.data = { ...node.data, mathFenceClosed: true }
        return
      }
      this.buffer()
      this.data.flowCodeInside = true
    },
    mathFlowFence(token) {
      const node = this.stack.findLast(entry => entry.type === 'math') as Math
      node.data = { ...node.data, mathPending: this.data.mathFlowInside !== true }
      exitMathFlowFence.call(this, token)
    },
    mathFlow(token) {
      const node = this.stack.findLast(entry => entry.type === 'math') as Math
      const source = this.sliceSerialize(token)
      node.data = { ...node.data, mathSource: source }
      exitMathFlow.call(this, token)
      const environment = /^\\begin\{([^}]+)\}/.exec(source)
      if (environment) node.value = `${environment[0]}\n${node.value}\n\\end{${environment[1]}}`
    },
    mathText(token) {
      const node = this.stack.findLast(entry => entry.type === 'inlineMath') as InlineMath
      const source = this.sliceSerialize(token)
      node.data = {
        ...node.data,
        mathSource: source,
        mathDisplay: source.startsWith('\\[') || (source.startsWith('$$') && !source.startsWith('$$$')),
      }
      exitMathText.call(this, token)
    },
  },
}

// Later micromark extensions run first: consume formula content after `$$`
// before upstream can interpret that opening line as display-fence metadata.
const streamingMathSyntax = [...gfmSyntax, streamingMath(), mathCompatibility()]

/**
 * Parse GFM without math for plain-text projections that preserve TeX source.
 * @param text - Markdown source.
 * @returns The mdast root.
 */
export function parseGfm(text: string): Root {
  return recoverLocalImages(fromMarkdown(text, {
    extensions: gfmSyntax,
    mdastExtensions: [gfmNodes],
  }), text)
}

/**
 * Parse GFM and TeX, retaining source and display-fence completion for rendering.
 * @param text - Markdown source.
 * @returns The mdast root.
 */
export function parseGfmWithMath(text: string): Root {
  const nodes = settledMathFromMarkdown()
  const presentation: Extension = {
    ...nodes,
    enter: {
      ...mathPresentation.enter,
      ...nodes.enter,
      mathFlow(token) {
        const handler = (this.sliceSerialize(token).startsWith('\\begin{')
          ? mathPresentation.enter?.['mathFlow'] : nodes.enter?.['mathFlow']) as Handle
        handler.call(this, token)
      },
    },
    exit: {
      ...mathPresentation.exit,
      ...nodes.exit,
      mathFlow(token) {
        const handler = (this.sliceSerialize(token).startsWith('\\begin{')
          ? mathPresentation.exit?.['mathFlow'] : nodes.exit?.['mathFlow']) as Handle
        handler.call(this, token)
      },
    },
  }
  return recoverLocalImages(fromMarkdown(text, {
    extensions: [...gfmSyntax, settledMath(text), mathCompatibility(true)],
    mdastExtensions: [gfmNodes, presentation, windowsPathDestinations()],
  }), text)
}

/** Parse a streaming reply, keeping pending formulas in the Markdown tail. */
export function parseStreamingGfmWithMath(text: string): Root {
  return recoverLocalImages(fromMarkdown(text, {
    extensions: streamingMathSyntax,
    mdastExtensions: [gfmNodes, mathPresentation, windowsPathDestinations()],
  }), text)
}
