---
kind: upgrade-guide
description: Explicit subagent reasoning overrides now require a provider and model, and explicit routes use the selected model’s default effort when effort is omitted.
---

# Explicit subagent reasoning selection

English | [中文](guide.zh.md)

## Change

Model-facing delegation calls can no longer supply only `reasoning_effort`. Explicit selection requires both `provider` and `model`. An explicit route without `reasoning_effort` uses that model’s default effort, even when it matches the configured or parent route. Omitting all three fields keeps configured or saved child defaults and compatible parent values. User settings and authorized model catalogs keep their existing fields.

## Migration

1. Update custom delegation prompts or tool callers that supply `reasoning_effort` alone to also supply the authorized `provider` and `model`. Use `list_subagent_models` to inspect available routes and model-specific efforts.
2. To keep the configured or saved child selection, omit all three fields. To keep a particular effort with an explicit route, include `reasoning_effort`.
3. Check the child’s recorded `request/header`: it contains the chosen route and resolved effort. An effort-only call returns a tool error before child creation.
