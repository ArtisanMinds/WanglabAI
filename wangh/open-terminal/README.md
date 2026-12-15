# WangH OpenTerminal integration

This directory contains the OpenTerminal executor used by WangH. The HTTP API requires the executor's API key; WangH resolves the authenticated user and chat before forwarding requests.

The local source is Open Terminal **0.19.1**, adopted from `subproject/open-terminal`
at `9b47074a273280574dc8727830a6c163d9dc4345`. Build the runtime with the root
`Dockerfile` target `executor`; its `open-terminal-source` stage installs this
package over the pinned base image. The production image and resource settings
come from `wangh/deploy/production/compose.json`. This source update does not
change a running deployment.

## Process and terminal ownership

Background processes and browser PTYs retain their `X-User-Id` and `X-Session-Id` owners. Listing, reading, writing, killing, and WebSocket attachment require the same identifiers. Private per-user executors omit `X-User-Id` consistently on HTTP and WebSocket requests; `X-Session-Id` still separates conversations sharing project files. Recreating a live PTY identifier returns 409 instead of replacing its process. Model subprocesses and browser terminals retain their separate lifecycle APIs.

Several viewers can attach to the same owned PTY. Each tracks its output cursor
and acknowledgements; closing one viewer preserves the shell and the other
viewers. Detached shells retain bounded output for reconnection. Command Stop
waits up to three seconds before forcing termination, then waits for the log's
final output before publishing the stopped state.

## Workspace search

The ordinary `GET /files/search` keeps its ranked filename results. The internal
`workspace=true` mode ports DSH's `packages/api/workspace-files/src/search.ts`
to this executor and returns `{matches, truncated, incomplete}` with relative
paths. `excluded_paths` is a JSON array of literal names or root-relative paths;
`show_hidden` and `respect_gitignore` select the native ripgrep options. VCS
metadata is excluded, directories derive from matching listed-file ancestors,
and results sort by depth then path. A search considers at most 100,000 files,
returns at most 512 matches, and has a 30-second deadline. Timeout and caller
disconnect terminate and reap ripgrep. No search runs against the shared DSH
host filesystem.

## Coding-agent processes

Upstream's native adapters are present in `open_terminal/agents`. Codex uses
`codex app-server --listen stdio://`; Claude Code uses `claude` with native
`stream-json` input/output. Agent sessions enforce the same user and chat owners.
`OPEN_TERMINAL_ENABLE_AGENTS=false` disables discovery and launch, and
`OPEN_TERMINAL_AGENTS=codex,claude-code` limits the provider list.

WangH currently exposes its existing browser PTY and DSH routes. The new native
agent routes are not connected to its chat UI, and the executor image does not
install Codex or Claude Code. A user-installed CLI can run directly inside the
existing PTY's filesystem permission boundary. Connecting a native agent to chat
requires selecting it as the conversation executor and mapping its approvals,
history, usage and cancellation; nesting it inside the DSH model loop would
duplicate those responsibilities.

## File comparison

The internal `POST /files/compare` operation accepts `original`, `revised`, optional `root`, and `ignore_whitespace`. WangH supplies the authorized workspace root and checks both paths before provisioning an executor. OpenTerminal checks filesystem permissions and real paths again, including symbolic-link escapes. The operation reads files and never rewrites them.

Comparison reuses [upstream OpenTerminal's implementation](../../subproject/open-terminal/open_terminal/utils/file_compare.py) at commit `542094a`. A separate Python process extracts text or spreadsheet cell values and returns line differences. Formatting, images, layout, and formula expressions are outside its comparison scope. Empty extraction and unsupported binary formats return an error rather than a misleading empty comparison.

Each input is limited to 50 MiB, two million extracted characters, and 50,000 lines. Extraction and diffing share a 60-second timeout; at most two comparisons run per executor. WangH accepts serialized results up to 16 MiB. Timeout or disconnect kills and awaits the child process. The gateway and Terminals policy proxy propagate cancellation before response headers arrive, including a response racing with cancellation. The frontend displays a bounded subset of rows while keeping the complete difference counts.
