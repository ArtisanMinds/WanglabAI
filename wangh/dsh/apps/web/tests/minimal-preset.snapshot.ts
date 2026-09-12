import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import type { AgentHandle } from '@deepseek-ai/dsh-agent'
import { CallId, createUserMessage } from '@deepseek-ai/dsh-llm'
import { SessionId } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-agent-presets'
import type {} from '@wanglab-ai/wangh-system-prompt'
import { assertFixtureInventory, launchWebScaffold, type WebScaffold } from './scaffold.ts'

const SNAPSHOT_DIR = fileURLToPath(new URL('./snapshots/minimal-preset', import.meta.url))
const FIXTURE = join(SNAPSHOT_DIR, 'session.jsonl')
const PROMPT = 'Reply exactly MINIMAL_PRESET_REQUEST_OK and stop.'

describe('minimal agent preset', () => {
  let scaffold: WebScaffold
  let agentHandle: AgentHandle

  beforeAll(async () => {
    scaffold = await launchWebScaffold({ replayFixture: FIXTURE })
    agentHandle = await scaffold.ctx.agents.create({
      sessionId: SessionId('minimal-preset-smoke'),
      meta: { cwd: scaffold.workspaceCwd, agentPreset: 'minimal' },
      agentOptions: { provider: 'deepseek-official', model: 'deepseek-v4-flash' },
      setup: agentCtx => scaffold.ctx.agentPresets.mount(agentCtx, 'minimal').then(() => undefined),
    })
  })

  afterAll(async () => {
    const failures: unknown[] = []
    await agentHandle?.dispose().catch((error: unknown) => failures.push(error))
    await scaffold?.close().catch((error: unknown) => failures.push(error))
    if (failures.length === 1) throw failures[0]
    if (failures.length > 1) throw new AggregateError(failures, 'minimal preset smoke teardown failed')
  })

  it.each(['minimal', 'standard'])('starts %s with native tools available and optional orchestration disabled', async (agentPreset) => {
    const sessionId = SessionId(`default-tools-${agentPreset}`)
    const created = await scaffold.ctx.apiProxy.sessions.create({
      rpcId: `create-${agentPreset}` as never,
      payload: { sessionId, cwd: scaffold.workspaceCwd, agentPreset },
    })
    if (!created.result.ok) throw new Error(created.result.error.message)
    const listed = await scaffold.ctx.apiProxy.tools.list({
      rpcId: `tools-${agentPreset}` as never,
      payload: { sessionId },
    })
    if (!listed.result.ok) throw new Error(listed.result.error.message)
    const enabled = listed.result.value.tools.filter(tool => tool.enabled).map(tool => tool.name).sort()
    const required = ['bash', 'edit', 'glob', 'grep', 'read', 'read_image', 'web_fetch', 'write']
    if (agentPreset === 'minimal') required.push('str_replace_editor')
    if (agentPreset === 'standard') {
      required.push('skill', 'web_search', 'todo_write', 'get_goal', 'create_goal', 'update_goal', 'job_output', 'job_list', 'job_kill')
    }
    const extensions = agentPreset === 'standard'
      ? ['ask_user_question', 'subagent', 'subagent_fork', 'send_message', 'interrupt_agent', 'list_agents', 'workflow', 'ralph']
      : ['ask_user_question', 'web_search', 'skill', 'subagent']
    expect(enabled).toEqual(required.sort())
    expect(listed.result.value.tools.filter(tool => tool.required).map(tool => tool.name).sort()).toEqual(required.sort())
    const agent = scaffold.ctx.agents.get(sessionId)!
    expect(scaffold.ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(enabled)
    for (const name of extensions) {
      const result = await scaffold.ctx.tools.execute({
        name, agent, arguments: {}, callId: CallId(`default-denied-${name}`), signal: new AbortController().signal,
      })
      expect(result).toMatchObject({ isError: true, error: { info: { code: 'UNKNOWN_TOOL' } } })
    }
    expect(agent.session.events.some(event => event.type === 'tool/selection' || event.type === 'skill/selection')).toBe(false)
  })

  it('sends the essential workspace prompt and schemas, then executes the persistent shell and editor', async () => {
    agentHandle.agent.followup(createUserMessage({
      content: [{ type: 'text', text: PROMPT }],
      source: { kind: 'user' },
    }))
    await agentHandle.agent.whenIdle()

    const requestHeader = agentHandle.agent.session.requestHeader()
    if (requestHeader === undefined) throw new Error('the minimal agent issued no model request')
    if (requestHeader.system === undefined) throw new Error('the minimal agent issued no system prompt')
    expect(agentHandle.agent.session.events.some(event => event.type === 'user/message'
      && event.data.source.kind === 'plugin'
      && event.data.source.plugin === '@wanglab-ai/wangh-system-prompt')).toBe(true)
    const presetFileSystem = scaffold.ctx.agentPresets.serviceFor(agentHandle.agent, 'fs')
    expect(presetFileSystem).toBeDefined()
    expect(presetFileSystem?.sandboxMode).toBeUndefined()
    expect(scaffold.ctx.agentPresets.serviceFor(agentHandle.agent, 'compaction')).toBeDefined()

    const stateDir = join(scaffold.workspaceCwd, 'persistent-state')
    await mkdir(stateDir)
    const signal = new AbortController().signal
    await scaffold.ctx.tools.execute({
      signal,
      callId: CallId('minimal-bash-state-setup'),
      name: 'bash',
      arguments: { command: `cd ${JSON.stringify(stateDir)} && export DSH_MINIMAL_STATE=PERSISTED` },
      agent: agentHandle.agent,
    })
    const bash = await scaffold.ctx.tools.execute({
      signal,
      callId: CallId('minimal-bash-state-read'),
      name: 'bash',
      arguments: { command: 'printf \'%s:%s\n\' "$DSH_MINIMAL_STATE" "$PWD"' },
      agent: agentHandle.agent,
    })
    const seedPath = join(scaffold.workspaceCwd, 'preset-smoke.txt')
    await writeFile(seedPath, 'MINIMAL_EDITOR_OK\n')
    const editor = await scaffold.ctx.tools.execute({
      signal,
      callId: CallId('minimal-editor-smoke'),
      name: 'str_replace_editor',
      arguments: { command: 'view', path: seedPath },
      agent: agentHandle.agent,
    })

    const text = (result: typeof bash): string => result.content
      .filter(block => block.type === 'text')
      .map(block => block.text)
      .join('')
      .replaceAll(scaffold.workspaceCwd, '{{cwd}}')
      .trimEnd()

    expect({
      prompt: requestHeader.system
        .replaceAll(process.cwd(), '{{checkout}}')
        .replaceAll(scaffold.workspaceCwd, '{{cwd}}')
        .split(scaffold.baseUrl).join('{{webUrl}}'),
      tools: requestHeader.tools?.map(tool => tool.name),
      bash: text(bash),
      editor: text(editor),
    }).toMatchInlineSnapshot(`
      {
        "bash": "PERSISTED:{{cwd}}/persistent-state",
        "editor": "Here's the content of {{cwd}}/preset-smoke.txt with line numbers (which has a total of 2 lines):
           1  MINIMAL_EDITOR_OK
           2",
        "prompt": "You are WangH, an AI working agent.

      The WangH implementation checkout is at {{checkout}}/. The checkout location and current working directory are separate values and may differ; never infer the working directory from this path. Use pwd to determine the current working directory. Use this checkout only to inspect or extend WangH itself.

      You are interacting with the user through the WangH Web workspace at {{webUrl}}. When the user refers to "this page", "this GUI", or "this app" without naming another target, they mean this GUI. The browser provides no implicit DOM, route, or screenshot context. The client-plugin HMR receiver is active, but client-plugin changes reload without a refresh only while \`pnpm run dev:web\` is also running from this same checkout to rebuild their bundles; verify that watcher before promising automatic updates. Every other change — the apps/web shell and plain packages — requires rebuilding the affected Web artifacts and verifying this existing URL after a page refresh. Starting another server does not update this GUI. The apps/web Vite entry builds the shell but is not a standalone application because only dsh web injects window.__DSH_BOOT__. Do not start a replacement server unless the user asks; if one is needed, use a managed background job and verify its exact URL.

      You are a concise working agent powered by the deepseek-v4-flash model. Your working directory is {{cwd}}. Handle direct questions, document reading, and focused changes with only the steps the request needs. When essential information is missing, ask one concise question in your reply. Use the registered write and edit tools for file changes; apply_patch is not a shell command in this environment. File tools resolve relative paths from this working directory. Bash has its own persistent shell state; use pwd when checking a changed directory. Document processing is built in: use pdftotext -layout or pypdf for PDF text, pdftoppm and Tesseract for scanned pages, python-docx for DOCX, python-pptx for PPTX, and openpyxl for XLSX. Read the needed pages or sections, cite filenames and pages, and verify generated files before linking their workspace paths.

      Paths prefixed with @ are files explicitly referenced by the user. Use the read tool when their contents are needed; do not claim to have inspected a file before reading it.

      Use the read tool — not shell commands like cat — to inspect text files. Results include line numbers. Use offset and limit to continue reading large files.

      Use the write tool to create files or completely replace file contents. Existing files are overwritten, so read an existing file first (the default fs-observation-policy requires it) and prefer edit for targeted changes.

      Use the edit tool for targeted changes to existing UTF-8 text files. It replaces literal old_string with new_string; by default old_string must appear exactly once. If old_string appears multiple times, provide a more specific old_string or set replace_all to true. Read the file first (the default fs-observation-policy requires it), unless you just created or edited it in this session.

      Use the glob tool — not shell find — to discover files by path pattern. A pattern with no "/" matches basenames at any depth, so "*" matches every file in the tree rather than its top level. Results are files only, never directories, and include hidden and ignored files: a result that fits comes back in modification-time order, while a larger one keeps the modification-time-ordered head.

      Use the grep tool — not shell grep or rg — to search file contents. Use read on a matched file when you need surrounding context.

      Use the web_search tool to discover current information on the web. The required queries array accepts 1–4 non-empty search queries; use a one-item array for a single search. It returns an optional answer plus a list of source URLs. Follow up with web_fetch when you need the full content of a specific result, and cite the relevant URLs as markdown links.

      Use the web_fetch tool to retrieve the content of a specific HTTP(S) URL (for example a result from web_search). It returns the page content decoded to text. Cite the URL as a markdown link when you use its content.

      When you successfully create or modify files, mention the primary outputs in your final response. Link primary outputs with Markdown links using their exact absolute file-tool paths, including HTML pages. Changed-file references can also use Markdown inline code with the exact file-tool path, or a basename when unique among the files changed in that turn.",
        "tools": [
          "bash",
          "edit",
          "glob",
          "grep",
          "read",
          "read_image",
          "str_replace_editor",
          "web_fetch",
          "web_search",
          "write",
        ],
      }
    `)
    expect(requestHeader.tools?.toSorted((left, right) => left.name.localeCompare(right.name)))
      .toEqual(scaffold.ctx.tools.schemas(agentHandle.agent).toSorted((left, right) => left.name.localeCompare(right.name)))
    await assertFixtureInventory(SNAPSHOT_DIR, ['session.jsonl'])
  })
})
