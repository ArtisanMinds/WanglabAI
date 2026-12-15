# dsh-rewind

DeepSeek Harness plugin: **in-window conversation rewind to any earlier user message**.<br />No forking, no window switch, Claude Code-style `/rewind` semantics.

English | [中文](README.zh.md)

WanglabAI bundles `dsh-rewind-plugin` 0.28.0 with session runtime 0.3.0-rc.1. The embedded WebUI lets you edit the latest prompt and rewind earlier prompts. Rewind removes the selected prompt and later turns from the active context and returns the prompt to an empty composer. Existing drafts and workspace files stay intact. The candidate list, preview and commit routes can resume a stored session after idle retirement.

[![npm version](https://img.shields.io/npm/v/dsh-rewind-plugin.svg)](https://www.npmjs.com/package/dsh-rewind-plugin)
[![npm downloads](https://img.shields.io/npm/dt/dsh-rewind-plugin.svg)](https://www.npmjs.com/package/dsh-rewind-plugin)
[![tests](https://img.shields.io/endpoint?url=https%3A%2F%2Fgist.githubusercontent.com%2FSiriLee%2Fdb3b9260351c2b26eb3d201c2ed29df1%2Fraw%2Fbadge.json)](https://github.com/SiriLee/dsh-rewind/actions/workflows/ci.yml)

![Rewind to an earlier message](../../../../../subproject/plugin/dsh-rewind/docs/preview.svg)

A deliberately focused plugin with one job: **rewind to any user message, no matter how far back, in place**.

- **In-place rewind, no new session** — the target message and everything after it are withdrawn from the model context *and* the rendered transcript, and the target's prompt is restored into the input field so you can re-send or edit it. It all happens inside the original session: no new branch, no leftover copy.
- **Conversation-only rewind** — returns the model context and transcript to an earlier user message; workspace files are left untouched.
- **Safety guarantees** — the session log only ever appends rewind markers and is never deleted or rewritten; tests are comprehensive, and maintenance continues across DSH upgrades. Security model: [docs/security-model.md](../../../../../subproject/plugin/dsh-rewind/docs/security-model.md).

## Preview

Every user message carries a **↶ rewind** button in its action row. Clicking it opens a confirmation popover for conversation rewind. You can also pick and rewind conveniently via the **`/rewind` and `/undo` commands**.

<table>
  <tr>
    <td align="center"><img src="assets/screenshots/rewind-button.png" width="440" alt="Per-message ↶ rewind button"><br><sub>Per-message ↶ rewind button</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="assets/screenshots/rewind-candidates.png" width="440" alt="/rewind candidate picker"><br><sub>/rewind candidate picker</sub></td>
  </tr>
</table>

## Install

**Command line**:

```sh
dsh plugin --profile <name> add dsh-rewind-plugin
```

**Graphical interface**: the **Plugins** page → **Add plugin** → enter `dsh-rewind-plugin` → install.

<img src="assets/screenshots/add-plugin.png" width="600" alt="Add plugin dialog: enter dsh-rewind-plugin in the field"><br>

The default install is built for the latest stable DSH release. If you are on a different DSH version, find a matching one in [Releases](https://github.com/SiriLee/dsh-rewind/releases).

> [!WARNING]
> The npm name `dsh-rewind` belongs to another author's package — install with `dsh-rewind-plugin`.

## Usage

1. Find the user message you want to rewind to in the conversation, or type `/rewind` (or its alias `/undo`) to open the rewind menu.
2. **Confirm it.** A small popover confirms conversation rewind.
3. After restoring the conversation, the original prompt from the selected message is restored into the input field so you can re-send or edit it.

**Keyboard**: the candidate picker and confirmation popover support ↑↓ to move, Enter to confirm, and Esc to cancel.

<details>
<summary><b>Edge notes</b></summary>

- **The withdrawn content is preserved** — it stays in the session log and can be inspected in the **Trajectory** panel; you can also disable the plugin to show it again (display only).
- **A rewind cannot be undone in place** — to carry the content forward, first disable the plugin so the withdrawn content shows again, then click **Branch into a new conversation** on the message just before the rewind; the new conversation's context will include it.
- **Interruptions rewind too** — a `steering` message the model hasn't read yet is also a valid rewind target, and withdrawing it does not interrupt the current run.
- **Rewinding a read message interrupts the running turn** — to ensure the rewind runs safely.

</details>

## Uninstall

```sh
dsh plugin --profile <name> remove dsh-rewind-plugin
```

The plugin's configuration entries are stored in the current Profile's config file `cordis.patch.yml`. To clean up completely, delete the corresponding entries manually.

## What this plugin changes

Compared with the default behavior:

| Dimension | Default behavior | This plugin |
| --- | --- | --- |
| Conversation rewind | Branch into a new conversation | **In-place rewind** — no new session branch, no window switch, no leftover session copies |

## How it works

The design rests on one principle: **conversation rewind masks, never deletes**, using DSH's native "hide + replace" mechanism.

### 1. Conversation rewind: a single "mask", not a delete

`append-only` is a hard rule: the session log only grows and is never rewritten — the foundation of auditability and privacy. A rewind never touches history; it makes a single move: append **one "empty message" marker** to the end of the log and use it to "mask + replace" the target message and everything after it, so the model and the UI see only what came before it.

- **One and the same log** — the append happens only in the current session's log: no new session, no new branch, so no residue or copy is left behind;
- **The marker is canonical** — the same "hide + replace" as the official `/compact`: `/compact` compresses a span of history into a summary, while `/rewind` swaps in an "empty message" marker. Because it is canonical, DSH's log replay, compaction, and resume preflight all recognize it and never mistake it for a real message;
- **The replacement is imperceptible** — the model ignores the marker, with no effect (verified empirically). Together with the plugin's UI handling, what you and the model see is exactly how the conversation looked at the target;
- **Content is preserved** — because this is "masking, not deleting", the withdrawn content stays in the log — auditable, traceable, and in principle manually recoverable.

> **Design note**: the entire conversation rewind is **a single append**. It's deterministic, auditable, and — because the log was never broken — a "clean" time-travel. Minimal action, complete semantics.



## Scope and division of labour

This plugin deliberately stays lightweight and focused on one thing — "conversation rewind". The following are **out of its scope**, and each has a better owner (see [design boundaries](../../../../../subproject/plugin/dsh-rewind/docs/boundaries.md)):

- **Subagent edits** — not tracked, and no rewind inside a subagent session: a subagent runs its own session, so its backups could never be restored by a rewind of the parent session, and none are kept for one.
- **Fork / branch rewind** — DSH already provides this ("branch in new chat"); no need to reinvent the wheel.

## Compatibility

- Supported DSH versions are declared by `package.json` `engines.dsh`.
- Compatibility definition, verification method, and version alignment: see [docs/compat/audit.md](../../../../../subproject/plugin/dsh-rewind/docs/compat/audit.md).

> [!WARNING]
> This project and DeepSeek Harness are both in developer preview. Pin exact versions in reproducible environments and review the behavior notes above.

## Known limitations

1. **Turn navigation keeps rewound turns** — the left-side turn navigation keeps an "unloaded" tick for each rewound turn, and hovering previews the withdrawn content. Only a display difference; no functional impact.
2. **A far rewind may show a blank transcript** — when the target predates the loaded history, the conversation area goes blank; click **Load earlier** to page back until the history appears.

> [!NOTE]
> Browser diagnostics are available; see [Browser diagnostics](../../../../../subproject/plugin/dsh-rewind/docs/compat/diagnostics.md).

## Engine contract

dsh-rewind provides the contract. Third-party DSH plugins can use dsh-rewind as their rewind engine, call its core operations through the API, and provide their own entry point.

- **Action interface.** Add a button, menu entry, or picker, and design how the user resumes from the withdrawn text — refill, edit, or another flow. Claim the action interface to replace the native trigger; this plugin's controls then hide.
- **Button-level takeover.** Take over only the row action's trigger; your own button opens the engine's panel.
- **Commands.** Add commands that call the engine, or take over `/rewind` and `/undo`; the engine unregisters its own commands while the takeover holds.
- **Effects.** Rewind the conversation in place. The contract accepts only `conversation` mode.
- **Targets.** Preview and commit accept exactly one of `messageId` or `seq`. The message action sends `messageId`; the owning session resolves its log position. The WebUI proxy preserves both forms within the owned conversation.
- **Packaging.** Optionally package the engine as a component of your plugin; your plugin then hosts its configuration.

Details: [engine contract](../../../../../subproject/plugin/dsh-rewind/docs/contracts/engine-v1.md) and [integration guide](../../../../../subproject/plugin/dsh-rewind/docs/contracts/integration.md).

## Security

This plugin only appends rewind-marker events to the session log; it never deletes or rewrites logged history. Workspace files are never touched by this localized build. It never touches your git repository, makes no network requests, and accesses no credentials. Full security model: [docs/security-model.md](../../../../../subproject/plugin/dsh-rewind/docs/security-model.md); to report a vulnerability, see [SECURITY.md](../../../../../subproject/plugin/dsh-rewind/SECURITY.md).

## Development

```sh
npm install            # devDeps from the npm registry
npm run check          # one-shot full gate: typecheck + build + test + verify:host + pack --dry-run
npm run typecheck      # tsc on all three surfaces (host + client + client-test)
npm test               # vitest: all unit and compatibility suites
npm run build          # esbuild: lib/index.js (host ESM) + lib/client.js (loader closure) + .d.ts
node scripts/verify-host.mjs   # end-to-end verification of the built artifact
```

`prepack` runs the full build, so `npm pack` / `npm publish` always ship a complete `lib/`. Install from npm or a packed tarball — a git checkout has no built `lib/`.

Maintainers: the source layout and architecture are in [docs/architecture.md](../../../../../subproject/plugin/dsh-rewind/docs/architecture.md); the harness interface reference is in [docs/harness-reference.md](../../../../../subproject/plugin/dsh-rewind/docs/harness-reference.md).

Contributing guide: [CONTRIBUTING.md](../../../../../subproject/plugin/dsh-rewind/CONTRIBUTING.md).

## Release

Releases go out through GitHub Actions Trusted Publishing (OIDC, no stored `NPM_TOKEN`): push a `v<version>` tag and CI publishes with Sigstore provenance.

```sh
npm version patch && git push origin <branch> --tags
```

One-time npm-side setup and the full workflow details: [docs/release/release.md](../../../../../subproject/plugin/dsh-rewind/docs/release/release.md).

## License

[MIT](LICENSE)

## WanglabAI alpha.4 adaptation

The local package uses `dsh-rewind-plugin` 0.28.0. Durable user messages use the native message action and `messageId`. Commands and steering messages can still use `seq`. Embedded WebUI verifies conversation ownership before forwarding the request to the session host.

- `POST /api/dsh-rewind/v1/preview` accepts `{"sessionId":"...","messageId":"..."}`
- `POST /api/dsh-rewind/v1/commit` accepts `{"sessionId":"...","messageId":"...","headSeq":122,"mode":"conversation"}`
- `POST /api/dsh-rewind/candidates`: `{"sessionId":"..."}`

Success responses are `{ok:true,value:...}`; errors are `{ok:false,error:{code,message}}`. The localized version only supports `conversation` mode; file checkpoints and workspace restoration are not connected to shared Workers. Conversation mode still withdraws context atomically through Session surface replacement.
