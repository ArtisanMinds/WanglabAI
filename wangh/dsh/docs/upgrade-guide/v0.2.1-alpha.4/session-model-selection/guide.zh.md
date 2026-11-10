---
kind: upgrade-guide
description: "Session 模型选择在步骤准备时固定，投影类型移至其所属包。"
---

# Session 模型选择从下一个步骤开始生效

[English](guide.md) | 中文

## 变更

ACP（Agent Client Protocol）的模型与推理强度变更从下一个模型步骤开始生效，包括工具后续步骤，不再固定整个提示词轮次。已准备的步骤及其重试保留捕获的选择。图片准入检查其开始时的路由；选项可能在步骤准备前改变路由。

`AgentLoop` 拥有持久 `modelSelection` 投影，并将 `agent.model` 构建为 `AgentModel`；API Session 控制器不再注册该投影。程序化恢复优先还原记录中的选择，包括尚未使用的选择，然后才回退到 `AgentOptions`。配置式 Agent-loop 恢复、headless 接管与 SDK 恢复会记录各自的部署路由；省略强度时，仅在路由相同的情况下保留已保存的显式强度。

插件必须在提示词组装前选定提供方、模型及可选的显式推理强度。已弃用的 `agent/request` 监听器仍在主循环的每次请求尝试中运行，可以调整其他控制参数，但不能改变提供方、模型或强度。未指定的强度在每次尝试时通过适配器默认值解析。压缩等辅助调用不会分发该事件。`installModelSelection` 只安装切换提示；其选择参数与 `ModelSelectionRef` 已移除。

客户端投影与 Host 状态类型移至 `dsh-agent/types`；API 包不再导出这些类型。

## 迁移

1. 在自定义 Cordis 组合中将 `dsh-session-projection` 与 `dsh-agent-loop` 一起挂载。循环构建 `agent.model`；消费方不需要独立的模型选择服务。
2. 将可变引用与选择 hook 替换为校验后的 `agent.model.select(selection)`，使用 `current()` 读取选择。在 Agent setup 中保留 `installModelSelection(agentCtx)` 以提供切换提示，并移除原来的选择参数。不要添加 `agent/request` 监听器。
3. 通过 `AgentOptions.maxTokens` 设置输出上限。其他逐请求控制参数覆盖没有替代 API；仍需要该行为时，保留现有监听器。
4. 程序化恢复覆盖路由时，仅在配置路由不变且省略强度时保留已保存的显式强度，再在 Agent setup 中调用 `agent.model.select(selection)`。单独的 `agentOptions` 只为没有选择或请求记录的 Session 提供回退值。
5. 通过 `agent/pre-step.modelSelection` 传入捕获的 `Readonly<ModelSelection>`，包含已选定的显式强度；`AssembleContext.modelSelection` 携带同一选择。直接调用 `SessionReferenceResolver.prepare()` 时，将路由作为第四个参数，放在可选信号之前。
6. 要求整轮使用同一个模型的 ACP 控制器，必须等待活跃提示词完成后再更改选项。验证轮次中的变更被记录为 `model/selection`、下一个步骤使用该选择，且恢复保留尚未使用的选择。
7. 从 `@deepseek-ai/dsh-agent/types` 导入 `ModelSelectionProjection`，替换 API 包别名。`ModelSelection` 仍位于 `dsh-agent/types`。仅在实现驱动器时从 `@deepseek-ai/dsh-agent` 导入 `ModelSelectionProjectionState`；普通读取使用 `agent.model.current()`。强度值使用 `dsh-llm/brand` 中的 `ReasoningEffortId`。

可信 Wanglab Host 在 Agent setup 中安装 `installModelSelectionOverride(agentCtx, readSelection)`。它覆盖本次存活运行的已保存选择，不改写请求记录。辅助调用和工具准入读取 `agent.model.current()`；请求头仍是历史投递证据。可选的 `imageGeneration` 随路由传递，省略时清除。
