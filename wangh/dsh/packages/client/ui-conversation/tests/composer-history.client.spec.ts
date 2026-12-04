// @vitest-environment jsdom
/** Prompt recall from the loaded Session history through the real input shell and the composer keymap. */
import { setImmediate } from 'node:timers/promises'
import { Context } from '@deepseek-ai/cordis'
import { MutableSessionEventSource } from '@deepseek-ai/dsh-api-session-controller/client'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { ContentBlock, MessageSource } from '@deepseek-ai/dsh-llm'
import { SessionSeq } from '@deepseek-ai/dsh-session/types'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { zh } from '../src/client/locales.ts'
import { fireEvent } from '@testing-library/react'
import {
  $createLineBreakNode, $createParagraphNode, $createTextNode, $getRoot, $getSelection, $setSelection, $isElementNode, $isTextNode, CLEAR_HISTORY_COMMAND, createEditor, KEY_ARROW_UP_COMMAND,
  UNDO_COMMAND,
} from 'lexical'
import { registerPlainText } from '@lexical/plain-text'
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import type { CommandClaim, InputTriggerController, SubmitOutcome } from '../src/client/contract/input.ts'
import { registerComposerKeymap } from '../src/client/input/editor/keymap.ts'
import { installDraftKeymap } from '../src/client/input/editor/view-binding.ts'
import { SessionInputShell, type SessionInputDeps } from '../src/client/input/facade.ts'

beforeEach(() => {
  localStorage.clear()
  const prior = Object.getOwnPropertyDescriptor(Range.prototype, 'getBoundingClientRect')
  Object.defineProperty(Range.prototype, 'getBoundingClientRect', { configurable: true, value: () => new DOMRect() })
  onTestFinished(() => {
    if (prior) Object.defineProperty(Range.prototype, 'getBoundingClientRect', prior)
    else Reflect.deleteProperty(Range.prototype, 'getBoundingClientRect')
  })
})

/** A loaded event window; `prompt` appends one durable user message, newest last. */
function history() {
  const events = new MutableSessionEventSource()
  // Starts above zero so a test can prepend an older page.
  let seq = 10
  const message = (content: readonly ContentBlock[], source: MessageSource = { kind: 'user' }): void => {
    events.append({ type: 'event', event: {
      type: 'user/message', seq: SessionSeq(seq++), time: 0, surfaceOp: 'append',
      data: createUserMessage({ content: [...content], source }),
    } })
  }
  return { events, message, prompt: (text: string) => { message([{ type: 'text', text }]) } }
}

function makeShell(overrides: Partial<SessionInputDeps> = {}): SessionInputShell {
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  const shell = new SessionInputShell({
    actx: ctx,
    defaultSink: () => Promise.resolve<SubmitOutcome>({ kind: 'success' }),
    commandAttachments: { serialize: () => Promise.resolve([]), release: () => {}, unsupportedNotice: token => token },
    ...overrides,
  })
  onTestFinished(() => { shell.dispose() })
  return shell
}

function withPrompts(...prompts: readonly string[]) {
  const h = history()
  for (const text of prompts) h.prompt(text)
  return { ...h, shell: makeShell({ events: h.events }) }
}

async function recall(shell: SessionInputShell, direction: 'prev' | 'next'): Promise<boolean> {
  let consumed = false
  shell.editor.update(() => {
    if ($getSelection() === null) $getRoot().selectEnd()
    consumed = shell.recallHistory(direction)
  }, { discrete: true })
  await setImmediate()
  return consumed
}

function triggers(claim: CommandClaim): InputTriggerController {
  return {
    lexicon: createSnapshotStore(new Map()),
    launcher: createSnapshotStore<string | null>(null),
    track: () => {},
    arbitrate: () => 'pass',
    onSpace: () => false,
    serializeReference: (_source, ref) => Promise.resolve(ref),
    adjudicate: () => Promise.resolve(undefined),
    resolveClaim: () => Promise.resolve(claim),
    openReference: () => false,
    toggleSource: () => {},
  }
}

async function undo(shell: SessionInputShell): Promise<string> {
  shell.editor.dispatchCommand(UNDO_COMMAND, undefined)
  await setImmediate()
  return shell.snapshot.draft
}

describe('loaded prompt recall', () => {
  it('steps through loaded prompts from an empty draft and returns to it past the newest', async () => {
    const { shell } = withPrompts('first', 'second')
    expect(await recall(shell, 'next')).toBe(false)
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('second')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('first')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('second')
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('')
    expect(await recall(shell, 'next')).toBe(false)
  })

  it('recalls nothing without an event window or loaded prompts', async () => {
    expect(await recall(makeShell(), 'prev')).toBe(false)
    expect(await recall(withPrompts().shell, 'prev')).toBe(false)
  })

  it('stashes typed text while recalling and restores it past the newest prompt', async () => {
    const { shell } = withPrompts('sent')
    shell.setDraft('typed')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('sent')
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('typed')
  })

  it('ends browsing once a recalled prompt is edited', async () => {
    const { shell } = withPrompts('first', 'second')
    expect(await recall(shell, 'prev')).toBe(true)
    shell.paste(' edited')
    expect(await recall(shell, 'next')).toBe(false)
    expect(shell.snapshot.draft).toBe('second edited')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('second')
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('second edited')
    shell.setDraft('')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('second')
  })

  it('ends browsing when the draft is replaced programmatically', async () => {
    const { shell } = withPrompts('sent')
    expect(await recall(shell, 'prev')).toBe(true)
    shell.setDraft('replacement')
    expect(await recall(shell, 'next')).toBe(false)
    expect(shell.snapshot.draft).toBe('replacement')
  })

  it('undoes each step as an ordinary edit, back to the empty draft', async () => {
    const { shell } = withPrompts('first', 'second')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(await recall(shell, 'prev')).toBe(true)
    shell.paste(' edited')
    expect(await undo(shell)).toBe('first')
    expect(await recall(shell, 'next')).toBe(false)
    expect(await undo(shell)).toBe('second')
    expect(await undo(shell)).toBe('')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('second')
  })

  it('keeps an undo target after a submission cut the history', async () => {
    const h = history()
    const shell = makeShell({ events: h.events })
    shell.setDraft('sent')
    shell.submit()
    await setImmediate()
    h.prompt('sent')
    expect(shell.snapshot.draft).toBe('')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('sent')
    expect(await undo(shell)).toBe('')
  })

  it('undoes the first step to the existing empty paragraph after the history was cut', async () => {
    const { shell } = withPrompts('sent')
    shell.setDraft('draft')
    shell.setDraft('')
    shell.editor.dispatchCommand(CLEAR_HISTORY_COMMAND, undefined)
    expect(await recall(shell, 'prev')).toBe(true)
    expect(await undo(shell)).toBe('')
  })

  it('recalls only human prompts with text, as plain text, and folds consecutive repeats', async () => {
    const h = history()
    h.prompt('older')
    h.prompt('again')
    h.prompt('again')
    h.message([{ type: 'text', text: 'injected context' }], { kind: 'retry' } as MessageSource)
    h.message([{ type: 'text', text: '' }])
    h.message([{ type: 'text', text: 'see ' }, { type: 'reasoning', text: 'not prompt text ' }, { type: 'text', text: '@src/a.ts' }])
    const shell = makeShell({ events: h.events })
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('see @src/a.ts')
    expect(shell.snapshot.occurrences).toHaveLength(0)
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('again')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('older')
    expect(await recall(shell, 'prev')).toBe(true)
  })

  it('keeps its place when a prompt is appended or an older page loads while browsing', async () => {
    const h = history()
    h.prompt('A')
    h.prompt('B')
    const shell = makeShell({ events: h.events })
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('B')
    h.prompt('C')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('A')
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('B')
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('C')
    h.events.prepend([{ type: 'event', event: {
      type: 'user/message', seq: SessionSeq(0), time: 0, surfaceOp: 'append',
      data: createUserMessage({ content: [{ type: 'text', text: 'older page' }], source: { kind: 'user' } }),
    } }], false)
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('B')
  })

  it('stays on a folded repeat when its newest copy is appended while browsing', async () => {
    const h = history()
    h.prompt('A')
    h.prompt('B')
    const shell = makeShell({ events: h.events })
    expect(await recall(shell, 'prev')).toBe(true)
    h.prompt('B')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('A')
  })

  it('retains its browsing snapshot when the shown prompt leaves the loaded window', async () => {
    const h = history()
    h.prompt('A')
    const shell = makeShell({ events: h.events })
    expect(await recall(shell, 'prev')).toBe(true)
    h.events.replace([], false)
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('A')
    expect(await recall(shell, 'next')).toBe(true)
    expect(shell.snapshot.draft).toBe('')
  })

  it('reads the window as it is when the arrow arrives', async () => {
    const h = history()
    const shell = makeShell({ events: h.events })
    expect(await recall(shell, 'prev')).toBe(false)
    h.prompt('arrived later')
    expect(await recall(shell, 'prev')).toBe(true)
    expect(shell.snapshot.draft).toBe('arrived later')
  })

  it('replaces a claimed command draft and cancels its pending chip restore', async () => {
    const claim: CommandClaim = { name: 'goal', token: '/goal ', submit: () => Promise.resolve({ kind: 'success' }) }
    const pending = Promise.withResolvers<CommandClaim | undefined>()
    const h = history()
    h.prompt('plain')
    const shell = makeShell({ events: h.events, inputTriggers: () => ({ ...triggers(claim), resolveClaim: () => pending.promise }) })
    shell.setDraft({ text: '', references: [], command: { token: '/goal ' } })
    expect(await recall(shell, 'prev')).toBe(true)
    pending.resolve(claim)
    await setImmediate()
    expect(shell.draftSnapshot).toEqual({ text: 'plain', references: [] })
    expect(shell.snapshot.phase).toBe('plain')
  })

  it('recalls through the key command after its update commits', async () => {
    const { shell } = withPrompts('sent')
    const root = document.createElement('div')
    root.contentEditable = 'true'
    document.body.append(root)
    onTestFinished(() => { shell.editor.setRootElement(null); root.remove() })
    shell.editor.setRootElement(root)
    onTestFinished(registerComposerKeymap(shell.editor, {
      arbitrate: () => 'pass', space: () => false, dismissPopup: () => {}, recallHistory: direction => shell.recallHistory(direction),
      canSubmit: () => true, submit: () => {}, intakeFiles: () => {}, pasteText: () => {},
    }))
    window.getSelection()?.collapse(root.firstElementChild ?? root, 0)
    expect(fireEvent.keyDown(root, { key: 'ArrowUp' })).toBe(false)
    await setImmediate()
    expect(shell.snapshot.draft).toBe('sent')
  })

  it('refuses while a submission holds the draft and after disposal', async () => {
    let release: (outcome: SubmitOutcome) => void = () => {}
    const claim: CommandClaim = {
      name: 'goal', token: '/goal ',
      submit: () => new Promise<SubmitOutcome>((resolve) => { release = resolve }),
    }
    const { shell } = withPrompts('sent')
    shell.setDraft('/goal ')
    shell.beginCommand(claim, { start: 0, end: 6, draftRev: shell.snapshot.draftRev })
    shell.submit()
    expect(shell.snapshot.phase).toBe('submitting')
    expect(await recall(shell, 'prev')).toBe(false)
    release({ kind: 'success' })
    await setImmediate()
    shell.dispose()
    expect(await recall(shell, 'prev')).toBe(false)
  })
})

describe('history arrow routing', () => {
  function bench(...lines: readonly string[]) {
    const { shell } = withPrompts('sent')
    const editor = shell.editor
    const root = document.createElement('div')
    root.contentEditable = 'true'
    document.body.append(root)
    onTestFinished(() => { editor.setRootElement(null); root.remove() })
    editor.setRootElement(root)
    const recallHistory = vi.fn<(direction: 'prev' | 'next') => boolean>(direction => shell.recallHistory(direction))
    const arbitrate = vi.fn((): 'consumed' | 'pass' => 'pass')
    onTestFinished(registerComposerKeymap(editor, {
      arbitrate, space: () => false, dismissPopup: () => {}, recallHistory,
      canSubmit: () => true, submit: () => {}, intakeFiles: () => {}, pasteText: () => {},
    }))
    editor.update(() => {
      $getRoot().clear()
      for (const line of lines) {
        const paragraph = $createParagraphNode()
        for (const [index, part] of line.split('\n').entries()) {
          if (index > 0) paragraph.append($createLineBreakNode())
          if (part !== '') paragraph.append($createTextNode(part))
        }
        $getRoot().append(paragraph)
      }
    }, { discrete: true })
    /** Collapse the DOM caret at a child offset of one paragraph, or inside that child's text. */
    const caret = (line: number, offset = 0, child?: number): void => {
      const block = root.children.item(line)
      if (block === null) throw new Error(`missing line ${String(line)}`)
      const text = child === undefined ? undefined : block.childNodes.item(child)?.firstChild
      if (child !== undefined && (text === undefined || text === null)) throw new Error(`missing text ${String(child)}`)
      root.focus()
      window.getSelection()?.collapse(text ?? block, offset)
      editor.update(() => {
        const paragraph = $getRoot().getChildAtIndex(line)
        if (!$isElementNode(paragraph)) throw new Error('missing lexical paragraph')
        if (child === undefined) paragraph.select(offset, offset)
        else {
          const leaf = paragraph.getChildren()[child]
          if (!$isTextNode(leaf) && !$isElementNode(leaf)) throw new Error('missing lexical text')
          leaf.select(offset, offset)
        }
      }, { discrete: true })
    }
    const key = async (name: 'ArrowUp' | 'ArrowDown', init: KeyboardEventInit = {}): Promise<boolean> => {
      const passed = fireEvent.keyDown(root, { key: name, ...init })
      await setImmediate()
      return passed
    }
    return { root, shell, editor, recallHistory, arbitrate, caret, key }
  }

  it('recalls on unmodified arrows the menu passes and consumes the key', async () => {
    const b = bench('draft')
    b.caret(0, 5, 0)
    expect(await b.key('ArrowUp')).toBe(false)
    expect(b.recallHistory).toHaveBeenLastCalledWith('prev')
    expect(await b.key('ArrowDown')).toBe(false)
    expect(b.recallHistory).toHaveBeenLastCalledWith('next')
    b.recallHistory.mockReturnValue(false)
    expect(await b.key('ArrowUp')).toBe(true)
  })

  it.each([{ shiftKey: true }, { altKey: true }, { ctrlKey: true }, { metaKey: true }, { isComposing: true }])(
    'leaves %j arrows to the browser', async (init) => {
      const b = bench('draft')
      b.caret(0, 5, 0)
      expect(await b.key('ArrowUp', init)).toBe(true)
      expect(b.recallHistory).not.toHaveBeenCalled()
    },
  )

  it('lets an open menu consume the arrow first', async () => {
    const b = bench('draft')
    b.caret(0, 5, 0)
    b.arbitrate.mockReturnValue('consumed')
    expect(await b.key('ArrowUp')).toBe(false)
    expect(b.recallHistory).not.toHaveBeenCalled()
  })

  it('recalls on the first or last line and leaves interior or selected text to native movement', async () => {
    const first = bench('top', '', 'bottom')
    first.caret(0, 0, 0)
    expect(await first.key('ArrowUp')).toBe(false)
    expect(first.shell.snapshot.draft).toBe('sent')

    const middle = bench('top', '', 'bottom')
    middle.caret(1)
    expect(await middle.key('ArrowDown')).toBe(true)
    middle.caret(2, 3, 0)
    expect(await middle.key('ArrowUp')).toBe(true)
    middle.caret(2, 0, 0)
    window.getSelection()?.extend(window.getSelection()?.anchorNode ?? middle.root, 6)
    expect(await middle.key('ArrowUp')).toBe(true)
    expect(middle.shell.snapshot.draft).toBe('top\n\nbottom')

    const last = bench('top', '', 'bottom')
    last.caret(0, 0, 0)
    expect(await last.key('ArrowUp')).toBe(false)
    last.caret(0, 4, 0)
    expect(await last.key('ArrowDown')).toBe(false)
    expect(last.shell.snapshot.draft).toBe('top\n\nbottom')
  })

  it('keeps native movement after typed line breaks until the first line is reached', async () => {
    const b = bench('a\n\nb')
    // Children: text a, <br>, <br>, text b.
    b.caret(0, 2)
    expect(await b.key('ArrowUp')).toBe(true)
    b.caret(0, 1, 3)
    expect(await b.key('ArrowUp')).toBe(true)
    b.caret(0, 0, 0)
    expect(await b.key('ArrowUp')).toBe(false)
    expect(b.shell.snapshot.draft).toBe('sent')
  })

  it('treats an empty draft as at its end and a missing or outside selection as not', async () => {
    const b = bench('')
    b.caret(0)
    expect(await b.key('ArrowUp')).toBe(false)
    window.getSelection()?.removeAllRanges()
    b.editor.update(() => { $setSelection(null) }, { discrete: true })
    expect(await b.key('ArrowDown')).toBe(true)
    const outside = document.createElement('span')
    document.body.append(outside)
    onTestFinished(() => { outside.remove() })
    window.getSelection()?.collapse(outside, 0)
    expect(fireEvent.keyDown(outside, { key: 'ArrowDown' })).toBe(true)
    expect(b.recallHistory).toHaveBeenCalledTimes(2)
  })

  it('does not recall without a mounted root to read the caret from', async () => {
    const b = bench('draft')
    b.caret(0, 5, 0)
    const editor = createEditor({ namespace: 'detached', onError: (error) => { throw error } })
    const shell = makeShell()
    const recallHistory = vi.fn<(direction: 'prev' | 'next') => boolean>(direction => shell.recallHistory(direction))
    onTestFinished(registerComposerKeymap(editor, {
      arbitrate: () => 'pass', space: () => false, dismissPopup: () => {}, recallHistory,
      canSubmit: () => true, submit: () => {}, intakeFiles: () => {}, pasteText: () => {},
    }))
    editor.update(() => { $getRoot().append($createParagraphNode()) }, { discrete: true })
    expect(editor.dispatchCommand(KEY_ARROW_UP_COMMAND, new KeyboardEvent('keydown', { key: 'ArrowUp' }))).toBe(false)
    expect(recallHistory).toHaveBeenCalledWith('prev')
  })

  it.each([
    { locked: true, machineBusy: false, recalls: false },
    { locked: false, machineBusy: true, recalls: false },
    { locked: false, machineBusy: false, recalls: true },
  ])(
    'the view gate passes recall through only when open: %j', ({ recalls, ...gate }) => {
      const editor = createEditor({ namespace: 'gated', onError: (error) => { throw error } })
      const root = document.createElement('div')
      root.contentEditable = 'true'
      document.body.append(root)
      onTestFinished(() => { editor.setRootElement(null); root.remove() })
      editor.setRootElement(root)
      onTestFinished(registerPlainText(editor))
      const shell = makeShell()
      const recallHistory = vi.spyOn(shell, 'recallHistory')
      onTestFinished(installDraftKeymap(editor, shell, {
        current: {
          t: makeTranslate(zh), ...gate, canSteerQueue: false, running: false, steeringAvailable: false, busyEnter: 'queue',
          intakeFiles: () => {}, uploadsPending: false, uploadsHeldText: '', showToast: () => {}, canAcceptDrop: false,
        },
      }))
      window.getSelection()?.collapse(root.firstElementChild ?? root, 0)
      expect(fireEvent.keyDown(root, { key: 'ArrowUp' })).toBe(true)
      expect(recallHistory).toHaveBeenCalledTimes(recalls ? 1 : 0)
    },
  )
})
