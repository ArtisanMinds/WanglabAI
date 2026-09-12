# Agent Note: Preset tools available by default

Status: implemented

English | [中文](2026-09-08-preset-default-tools.zh.md)

## Problem

The optional-capabilities-off policy in the [workspace decision](2026-09-05-workspace-files-and-capability-defaults.md) required users to enable ordinary tools before a task. Installed PDF guidance could be hidden from its loader, and Work's full preset behaved like a restricted Chat session. Automatic empty selections were persisted without a user-origin marker, making them indistinguishable from an explicit choice when considered in isolation.

## Decision

The [Work orchestration and Market draft decision](2026-09-09-work-orchestration-and-market-drafts.md) supersedes the manual orchestration defaults and active-draft Market insertion below. The remaining Skill, permission, and explicit-selection rules remain applicable.

Chat selects `minimal`: file, Shell, Fetch, basic document processing, and compaction remain available, Search requires explicit selection, and Skills, Ask Question, and specialized tools are unavailable. Work selects `standard`, enabling native tools including Search, task, goal, and background-job controls; Ask Question, subagents, and workflows start disabled and require manual selection. The model chooses when to call available tools without loading document Skills. Availability leaves execution permissions, user isolation, approvals, and quotas under their existing owners.

Extensions contains manual questions and orchestration switches plus explicit Skill commands. Skill sections start collapsed, and empty MCP groups are absent. Specialized presentation, paper, patent, WeChat writing, and report bundles set `disable-model-invocation: true`; selecting one inserts its native `/name` invocation into the draft. Submission loads the complete instruction body through `dsh-tool-skill` and records its existing `skill-invocation` context. The transcript labels that row `Skill loaded` in English or `已加载技能` in Chinese. Selection preserves draft text and attachments and never sends a prompt. Basic document tools have no Skill entry.

Tool switches use the existing durable events with `source: 'user'`; automatic restoration and preset operations do not add that marker. Bulk actions affect only optional tools. A restricted Skill selected for invocation is enabled through the native Skill selection RPC before insertion. Cold resume ignores only the legacy initial empty Skill selection directly followed by automatic tool initialization before a turn. Later explicit empty or nonempty selections remain authoritative. This supersedes only the defaults portion of the workspace decision; its layout, data ownership, and recycle rationale remain active.

The host registry mounts workspace and bundled filesystem skill providers separately. A cold draft has no active AgentRun route for its Executor, so workspace discovery can fail before reaching installed skills when all roots share one provider. The base bundle passes `DSH_BUNDLED_SKILL_DIR` explicitly to the isolated host provider; browser catalog reads do not start an Agent. Existing registry ranks preserve project and user overrides once the Executor is available.

Files offers original-byte downloads from its tree and preview toolbar, including when a preview exceeds its size limit. WangH resolves the owned chat, validates the current workspace path, and streams from that user's Executor. A preview buffer is not a download source. The `DSH-better-sidebar` reference demonstrates this user interaction, but its current remote/session APIs and host-local file/PTY routes do not match the vendored runtime and private execution model. The integration uses the existing authenticated Files routes instead of mounting that full package.

The OpenWebUI market stores each user's selected library in their existing settings row, independently of session-level Skill activation. It starts empty, describes each workflow's purpose, inputs, outputs, and task examples, and filters the native browser catalog to the selected library. A validated bridge uses the existing Skill selection RPC and input machine to insert a command and example while preserving the draft. The capabilities view compares mode defaults with actual tool selection using checkmarks, with Fetch before Search and distinct icons. PPT_Gen uses the public command `/ppt-gen`, reused upstream design references, and local editable PPTD-to-PowerPoint generation; the existing Draw.io route also remains available. Its complete instructions still load only after user invocation.

## Alternatives considered

- **Require document Skill selection:** declined because ordinary PDF and Office work uses installed execution tools. Only specialized workflows need deterministic instruction loading.
- **Enable orchestration by default:** declined because delegation and workflows are explicit user choices, independently of native tool availability.
- **Discard every old selection:** declined because later user choices must survive resume. Only the identified automatic initialization pair has an unambiguous migration rule.
- **Mount the complete sidebar package:** deferred because it needs newer host APIs and an adapter for private user execution. The existing Files panel provides downloads without changing session persistence or adding another Terminal owner.

## Consequences

Work presents more native tool schemas than Chat; delegation and workflows require an explicit switch. Chat search also requires explicit selection. Specialized Skills are available only in Work and load on invocation, while basic document work in both modes requires no instruction-loader call. Existing explicit choices remain effective within the active preset's capabilities. Gateway execution-denial and restore regressions, the assembled Skill invocation transcript, and original-byte download checks cover the observable behavior; enabling a tool does not prove that an upstream provider supports its hosted search protocol.
