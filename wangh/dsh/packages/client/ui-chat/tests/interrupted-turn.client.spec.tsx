// @vitest-environment jsdom
/**
 * A Turn that restart recovery closed with `interrupted` reads as stopped: its
 * terminal notice uses the stopped title with localized guidance, and the Turn
 * stays expanded like a user-stopped or failed one.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import type { ChatConversationViewNode, ChatNode } from '@deepseek-ai/dsh-client-ui-chat/client'
import type { ChatNodeViewProps } from '../src/client/contract/slots.ts'
import { TurnErrorNodeView } from '../src/client/chat/MessageItem.tsx'
import { turnProcessAlwaysOpen } from '../src/client/contract/turn-process.ts'
import { zh } from '../src/client/locale.ts'

afterEach(cleanup)

const t: ChatNodeViewProps['t'] = makeTranslate(zh, commonZh)

function turnErrorNode(code: string | undefined, message: string): ChatConversationViewNode {
  return {
    key: `fixture:turn-error:${code ?? 'none'}`,
    kind: 'turn-error',
    id: '1',
    target: 'chat',
    anchorSeq: 3,
    location: { kind: 'session' },
    visibility: 'visible',
    data: { kind: 'turn-error', seq: 3, time: 3, turn: 1, step: 1, message, ...code === undefined ? {} : { code } },
  } as ChatConversationViewNode
}

function closedTurn(reason: string): ChatNode {
  return {
    location: {
      kind: 'turn',
      turn: { turn: 1, status: 'closed', end: { data: { reason: { kind: reason } } } },
    },
  } as never
}

describe('interrupted Turns', () => {
  it('titles the notice as stopped and shows localized restart guidance without the code', () => {
    const props = { node: turnErrorNode('INTERRUPTED', 'The DSH process exited before this turn finished.'), t }
    const view = render(<TurnErrorNodeView {...props as ChatNodeViewProps<'turn-error'>} />)
    expect(view.getByRole('status').textContent).toBe('任务已停止服务在本轮完成前重启，本轮已中止。未完成的工具调用结果未知。')
    expect(view.container.textContent).not.toContain('INTERRUPTED')
    expect(view.container.textContent).not.toContain('DSH process')
  })

  it('keeps an interrupted Turn open like stopped and failed Turns', () => {
    expect(turnProcessAlwaysOpen(closedTurn('interrupted'))).toBe(true)
    expect(turnProcessAlwaysOpen(closedTurn('aborted'))).toBe(true)
    expect(turnProcessAlwaysOpen(closedTurn('error'))).toBe(true)
    expect(turnProcessAlwaysOpen(closedTurn('completed'))).toBe(false)
  })
})
