---
kind: upgrade-guide
description: The standard preset now starts fresh subagents on DeepSeek Flash instead of inheriting the parent model.
---

# Standard subagents default to DeepSeek Flash

English | [中文](guide.zh.md)

## Change

The Web `standard` preset's `tool-subagent` row now sets `agentOptions.provider: deepseek-official` and `agentOptions.model: deepseek-flash`. WangH parent run providers derive an independently authorized Flash route through `parentProviderRoute`. The parent keeps its selected model. Missing Flash access fails child startup. Existing explicit child selections and the `subagent_fork` tool retain their behavior.

## Migration

1. Ensure the deployment provides an authorized DeepSeek Flash model for users who delegate through `standard`. WangH grants the child provider from the same model directory used for conversation admission.
2. If `$DSH_HOME/profiles/web/cordis.patch.yml` overrides the `preset-standard` tool row, copy its `agentOptions` and `parentProviderRoute` values from the shipped `packages/bundle/web-app/presets/standard.patch.yml` to adopt the default. To keep inheritance, omit both fields in the override.
3. Start a fresh child and check its recorded request header: the child should use `deepseek-flash`, while the parent's header retains the selected model.
