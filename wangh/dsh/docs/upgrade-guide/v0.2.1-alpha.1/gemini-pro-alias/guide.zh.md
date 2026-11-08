---
kind: upgrade-guide
description: Gemini 模型路由不再提供本地 gemini-3.1-pro 别名。
---

# 移除 Gemini 3.1 Pro 本地别名

[English](guide.md) | 中文

## 变更

Gemini 路由不再提供从 `gemini-3.1-pro-preview` 复制而来的本地 `gemini-3.1-pro` 别名。点名该别名或覆盖该别名的 profile 将无法再解析此模型。

## 迁移

1. 从活动 profile 的 `cordis.patch.yml` 中 `models` 与 `modelOverrides` 删除 `gemini-3.1-pro`。
2. 在 Models 设置中选择另一个已配置的 Gemini 模型，并确认它出现在模型选择器中。
