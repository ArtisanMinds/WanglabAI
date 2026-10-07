---
kind: upgrade-guide
description: standard 预设现在让全新子 agent 使用 DeepSeek Flash，而不再继承父模型。
---

# Standard 子 agent 默认使用 DeepSeek Flash

[English](guide.md) | 中文

## 变更

Web `standard` 预设的 `tool-subagent` 行现在设置 `agentOptions.provider: deepseek-official` 与 `agentOptions.model: deepseek-flash`。WangH 父运行 provider 通过 `parentProviderRoute` 派生单独授权的 Flash 路由。父 agent 保持所选模型。缺少 Flash 权限会导致子 agent 启动失败。现有显式子模型选择与 `subagent_fork` 工具保持原有行为。

## 迁移

1. 确保部署为通过 `standard` 委派任务的用户提供授权的 DeepSeek Flash 模型。WangH 从会话准入使用的同一模型目录授权子 provider。
2. 若 `$DSH_HOME/profiles/web/cordis.patch.yml` 覆盖 `preset-standard` 工具行，请从随发行版提供的 `packages/bundle/web-app/presets/standard.patch.yml` 复制其 `agentOptions` 与 `parentProviderRoute` 值，以采用新默认设置。若需保持继承行为，请在覆盖项中省略这两个字段。
3. 启动一个全新子 agent 并查看其已记录请求头：子 agent 应使用 `deepseek-flash`，父请求头则保留所选模型。
