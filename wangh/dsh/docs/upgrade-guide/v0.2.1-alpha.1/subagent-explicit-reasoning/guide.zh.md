---
kind: upgrade-guide
description: 显式子代理推理等级覆盖现在要求提供 provider 与 model，显式路由省略等级时使用所选模型的默认等级。
---

# 显式选择子代理推理等级

[English](guide.md) | 中文

## 变更

面向模型的委派调用不能再单独提供 `reasoning_effort`。显式选择必须同时提供 `provider` 与 `model`。显式路由省略 `reasoning_effort` 时，即使与配置或父级路由相同，也会使用该模型的默认等级。省略全部三个字段时，会保留配置或已保存的子级默认值及兼容的父级值。用户设置与授权模型目录保留现有字段。

## 迁移

1. 修改单独提供 `reasoning_effort` 的自定义委派提示词或工具调用方，同时提供获授权的 `provider` 与 `model`。使用 `list_subagent_models` 查看可用路由与模型支持的推理等级。
2. 要保留配置或已保存的子级选择，省略全部三个字段。显式路由需要保留特定等级时，提供 `reasoning_effort`。
3. 检查子级记录的 `request/header`，确认所选路由与解析后的等级。仅提供等级的调用会在创建子级前返回工具错误。
