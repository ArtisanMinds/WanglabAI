// @vitest-environment jsdom
/** Tool updates share the context disclosure while keeping names and counts readable. */
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import { ContextInjectionRow } from '../src/client/chat/ContextInjectionRow.tsx'
import { en, zh } from '../src/client/locale.ts'

afterEach(cleanup)

describe.each([
  { locale: 'en', t: makeTranslate(en, commonEn), title: 'Tools updated', summary: '2 added, 1 removed', added: 'Added: search, read_file', removed: 'Removed: old_search' },
  { locale: 'zh', t: makeTranslate(zh, commonZh), title: '工具已更新', summary: '新增 2 个，移除 1 个', added: '新增：search, read_file', removed: '移除：old_search' },
])('tool update disclosure ($locale)', ({ t, title, summary, added, removed }) => {
  it('shows counts collapsed and compact name lists when expanded', () => {
    render(<ContextInjectionRow
      content={[{ type: 'tool-addition', toolName: 'search' }, { type: 'tool-addition', toolName: 'read_file' }, { type: 'tool-removal', toolName: 'old_search' }]}
      source={{ kind: 'tool-registry' }}
      producer={{ role: 'inject', label: 'tool-registry' }}
      form={null}
      t={t}
    />)
    const row = screen.getByRole('button', { name: new RegExp(title) })
    expect(row.getAttribute('aria-expanded')).toBe('false')
    expect(screen.getByText(summary)).toBeTruthy()
    expect(screen.queryByText('tool-registry')).toBeNull()
    fireEvent.click(row)
    expect(screen.getByText(added)).toBeTruthy()
    expect(screen.getByText(removed)).toBeTruthy()
    expect(screen.queryByText(/Active tools:/)).toBeNull()
  })
})

it.each([
  ['tool-addition', 'Tool added: last_tool'],
  ['tool-removal', 'Tool removed: last_tool'],
] as const)('names a single %s without a disclosure', (type, label) => {
  render(<ContextInjectionRow
    content={[{ type, toolName: 'last_tool' }]}
    source={{ kind: 'tool-registry' }}
    producer={{ role: 'inject', label: 'tool-registry' }}
    form={null}
    t={makeTranslate(en, commonEn)}
  />)
  expect(screen.getByText(label)).toBeTruthy()
  expect(screen.queryByRole('button')).toBeNull()
  fireEvent.click(screen.getByText(label))
  expect(screen.queryByText(/Active tools:/)).toBeNull()
})

it('localizes known runtime context and keeps the user’s paths and unknown sections', () => {
  const workspace = '/work/中文 "project"'
  const additional = ['/cache/shared', '/work/额外']
  const sections = [
    { name: 'working-directory:current', text: `Current working directory: ${JSON.stringify(workspace)}.` },
    {
      name: 'sandbox:policy',
      text: `Current DSH file policy: workspace-write. Any available operation enforced by the DSH file sandbox may modify files under the session workspace: ${JSON.stringify(workspace)}. Additional writable directories: ${JSON.stringify(additional)}. On Windows, these additional grants apply to file tools only, not sandboxed processes. Some platform temporary areas may also be writable.`,
    },
    { name: 'harness:source', text: 'Current DeepSeek Harness implementation checkout: "/opt/dsh-runtime/node_modules/.pnpm".' },
    { name: 'user:instructions', text: 'Keep the string "Current working directory: /example" as written.' },
  ]
  const { container } = render(<ContextInjectionRow
    content={[{ type: 'text', text: 'runtime fixture' }]}
    source={{ kind: 'runtime-context', form: 'snapshot', sections }}
    producer={{ role: 'inject', label: 'runtime-context' }}
    form="snapshot"
    t={makeTranslate(zh, commonZh)}
  />)
  fireEvent.click(screen.getByRole('button', { name: /运行环境/ }))
  expect(container.textContent).toContain(`当前工作目录：${JSON.stringify(workspace)}`)
  expect(container.textContent).toContain(`额外可写目录：${JSON.stringify(additional)}`)
  expect(container.textContent).toContain('WanglabAI 运行时')
  expect(container.textContent).not.toContain('/opt/dsh-runtime')
  expect(container.textContent).toContain(sections[3]!.text)
  expect(sections[2]!.text).toContain('/opt/dsh-runtime')
})

it('reads a historical runtime context whose source carried no sections', () => {
  const workspace = `/home/user/workspace/.wangh/chats/${'a'.repeat(64)}`
  const text = 'Current runtime context. This snapshot supersedes earlier runtime-context snapshots.\n\n'
    + `Current working directory: "${workspace}/project".\n\n`
    + 'Current DeepSeek Harness implementation checkout: "/opt/dsh-runtime/node_modules/.pnpm".'
  const { container } = render(<ContextInjectionRow
    content={[{ type: 'text', text }]}
    source={{ kind: 'plugin', plugin: '@deepseek-ai/dsh-system-prompt' }}
    producer={{ role: 'inject', label: '@deepseek-ai/dsh-system-prompt' }}
    form={null}
    t={makeTranslate(zh, commonZh)}
  />)
  fireEvent.click(screen.getByRole('button', { name: /运行环境/ }))
  const body = container.querySelector('[data-context-text]')?.textContent
  expect(body).toContain('当前工作目录：~/project')
  expect(body).not.toContain(workspace)
  expect(body).not.toContain('node_modules')
})

it('localizes a recorded time without changing its timestamp or time zone', () => {
  const time = 'Time sampled while preparing turn 2, step 3: 2026-12-13T02:00:00+08:00[Asia/Shanghai]\n'
    + 'Browser time zone for this request: mixed ["Asia/Shanghai","UTC"]. Ask the user to clarify otherwise-unqualified dates and times.\n'
    + 'Elapsed since the preceding step context: 1m 5s.'
  const { container } = render(<ContextInjectionRow
    content={[{ type: 'text', text: time }]}
    source={{ kind: 'time-context', form: 'snapshot', sections: [{ name: 'time-context', text: time }] }}
    producer={{ role: 'inject', label: 'time-context' }}
    form="snapshot"
    t={makeTranslate(zh, commonZh)}
  />)
  fireEvent.click(screen.getByRole('button', { name: /时间信息/ }))
  expect(container.textContent).toContain('第 2 轮第 3 步的采样时间：2026-12-13T02:00:00+08:00[Asia/Shanghai]')
  expect(container.textContent).toContain('多个浏览器时区：["Asia/Shanghai","UTC"]')
  expect(container.textContent).toContain('距上一步上下文：1 分钟 5 秒')
  expect(container.querySelector('[data-context-snapshot-supersedes]')).toBeNull()
})

it('renders stored official-plugin entries in the localized skill catalog', () => {
  const officialDescription = 'Check DSH’s plugins when the user asks how to do something in this app, whether it can, or says a capability is missing or should change: input, thinking or title display, session search, terminals, worktrees, desktop control, automation, access, approvals, badges or signatures, plugin sources; or a task needs Example Connector. Not a request to develop DSH, even in its repo: load before reading files. Not for other tasks or quoted wishes.'
  render(<ContextInjectionRow
    content={[{ type: 'text', text: 'skill catalog' }]}
    source={{ kind: 'skill-catalog', form: 'catalog', entries: [
      { name: 'official-plugins', description: officialDescription },
      { name: 'local-plugin', description: 'Local DSH development and maintenance' },
    ] }}
    producer={{ role: 'inject', label: 'skill-catalog' }}
    form="catalog"
    t={makeTranslate(zh, commonZh)}
  />)
  fireEvent.click(screen.getByRole('button', { name: /技能目录/ }))
  expect(screen.getByText('官方插件')).toBeTruthy()
  expect(screen.getByText(/Example Connector/)).toBeTruthy()
  expect(screen.getByText('Local DSH development and maintenance')).toBeTruthy()
})
