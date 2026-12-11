# dsh-context (Wanglab DSH adapter)

This package provides the session Context projection and Context UI for Wanglab's DeepSeek Harness build. It is adapted from the authorized local `subproject/plugin/dsh-context` source and keeps the upstream Apache-2.0 license.

Wanglab's 0.92.0 build includes the updated Context Browser step picker, timeline tooltips, and session-panel statistics. Recent step tooltips read a bounded window of the active session. The local Agent graph remains available in the Context view.

The adapter is scoped to the active conversation session. Host routes expose only the detail, delta, facts, history, command-page, attachment, and agent-head reads required by the Context timeline, browser, modal, session panel, and Better Sidebar tab. Global overview, fleet, recommendation, balance, cost catalogue, skills, backfill, snapshot, version, and sweep services are not mounted.

The browser registers the existing DSH conversation Context tab, session-panel section, modal, command, and native `sidebarRightTabs` protocol. It uses the host's per-session sidebar surface and does not create a second session list or filesystem/task system.

Prompt-prefix and prompt-suffix mutation is intentionally disabled. This adapter is read-only with respect to Context data and does not change shared system-prompt settings.

The Context action beneath each assistant reply uses the same theme colors as the adjacent Copy action, including on hover.

Build checks:

```sh
node node_modules/typescript/bin/tsc -b packages/extensions/dsh-context/tsconfig.host.json
node node_modules/typescript/bin/tsc -b packages/extensions/dsh-context/tsconfig.client.json
```

License: Apache-2.0, retained from the authorized upstream package.
