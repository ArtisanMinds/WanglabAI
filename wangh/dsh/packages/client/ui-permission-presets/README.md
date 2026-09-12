# @deepseek-ai/dsh-client-ui-permission-presets

English | [中文](README.zh.md)

Permission browser settings for future sessions. The General-settings row reads the explicitly exposed `permission` Settings descriptor, derives its options from the host's dynamic `defaultPreset` enum, and writes one `settings.mutate` path operation with the descriptor revision. Its observable rides the slot system's `hooks` compartment, so the renderer owns React hook binding; a push invalidation refetches the descriptor. This value applies only when a later session is created; changing it does not switch the current session. Choosing Full access requires an explicit risk acknowledgement before the row writes it. Built-in labels translate when rendered, so changing the locale updates loaded options without changing stored preset ids; custom labels remain host-supplied.

The current-session permission control is externalized in the composer. This package does not add `/permission` to the Command menu and does not decorate the host command.

The `/client` exports are the plugin body (`apply`/`inject`).

## Model Experience

Indirectly, through the Settings row, a future session starts with whole-value knob events (`permission/preset`, `sandbox/mode`, `approval/policy`); those events select the sandbox mode and approval policy later tool calls resolve, and settings interaction adds no prompt content.

#### KV Cache effect

No direct invalidation; the knob consumers own any request-prefix changes.

## Known Limitations and Deferred Work

- **The Settings row is Web-only** — non-Web clients do not receive this browser contribution.
