# Agent Note: Provider-Neutral WangH Search

Status: implemented

[English](2026-08-23-provider-neutral-wangh-search.md) | 中文

## Problem

WangH 会在共享的持续热加载 DSH worker 上运行互不相关的用户与会话模型。为每次 `web_search` 再发起一个模型请求，会把搜索正确性绑定到所选模型的 Hosted 工具支持、协议响应字段、提供方计费和网关行为。即使会话适配器与普通 DSH 函数工具调用均有效，缺少 Hosted 结果块仍会产生特定协议错误。这个辅助轮次还会增加模型延迟并改变缓存行为，却不会进入会话模型自身的请求前缀。

## Decision

搜索提供方决策由[运行模型接纳与原生搜索](2026-09-07-run-model-admission-and-native-search.md)取代。本笔记保留 Anthropic 相邻用户角色规范化和嵌入式目录失效的决策依据。

WangH 向每种受支持的会话适配器公开 DSH 的普通 `web_search` 函数工具。每个适配器分别通过原生 Chat Completions、Responses、Anthropic Messages 或 Gemini 请求格式序列化函数 schema。工具执行始终选择一个明确配置的协议无关 MCP 检索插件。任何会话协议都不会再启动辅助模型轮次，DeepSeek Chat Completions 也不会借用 Claude Messages 解析器。

在 Anthropic Messages 序列化之前，适配器会将相邻的人类角色消息具体化为一个协议轮次。DSH 会将人类提示与请求时运行上下文保持为两条独立持久消息，但 Messages 协议将相同角色的连续消息定义为一个轮次。显式规范化可在否则只保留最后一条消息的兼容网关上保留两份输入，且不会重写其他协议的历史。

部署插件调用 Exa MCP 搜索操作，所有尝试共享同一个 25 秒 deadline；它会限制响应体大小，接受 JSON-RPC 或 SSE envelope，并把带标签的结果记录映射为 DSH `WebSearchSource`。连接级 `fetch` 失败可在该 deadline 内进行最多 3 次总尝试，并使用有界指数退避。HTTP 拒绝、响应解析失败和调用方取消不会重试。DSH web 消费方继续负责查询验证、取消、结果上限、日志和面向模型的渲染。中立端点不需要会话凭据，因此每个 Run 只写入所选模型路由的凭据。

DeepSeek 会话路由遵循 DSH 已安装的 DeepSeek catalog 适配器并使用 `openai-completions`。旧版 New API 连接可能在同一个基址公开 Chat Completions 与 Anthropic Messages；连接级 Messages 标签不会覆盖明确的 DeepSeek 模型适配器。DSH DeepSeek 搜索包仍可用于独立 profile，但 WangH 会禁用它，并把 `wanglab-mcp` 指定为唯一搜索提供方。

## Alternatives considered

**使用每个会话模型的 Hosted 搜索。** 原生 Hosted 工具可以保留提供方特有引用，但不同网关与模型的支持和结果证据并不一致。它还会增加一个辅助模型轮次、改变计费与缓存行为，并在已观察到的网关上超过 web 工具预算。WangH 把 provider 协议留在模型适配器中，把工具实现统一为中立检索。

**为所有会话使用一个管理员指定的搜索模型。** 这会集中解析逻辑，但仍需支付并等待另一个模型轮次，使搜索可用性依赖该模型，并让每个查询经过无关的模型协议。

**只使用 DeepSeek 官方搜索提供方。** 该提供方适用于专用 DeepSeek 端点，但把它的 Messages 解析器用于 GPT、Claude、Gemini 或通用 Chat Completions 结果并不正确。它作为可选 DSH 提供方保留，而不是 WangH 的通用执行器。

## Consequences

搜索错误不再跨越模型协议。每种模型仍会在原生 DSH 请求中接收相同且稳定的工具 schema，而搜索操作只有一个响应 parser、一套超时策略，并且没有第二次模型请求。这也能保持会话请求前缀稳定，以便 provider 缓存命中。

Anthropic 兼容网关会在一个用户轮次中收到完整的人类任务与运行上下文。持久 Session 仍保留两者独立的所有权与来源，GPT、DeepSeek 与 Gemini 的请求历史则保持不变。

WangH 依赖已配置的 MCP 检索服务及其带标签结果格式。瞬时请求传输失败最多尝试 3 次，并且不会延长 25 秒 deadline。耗尽尝试后的提供方错误会成为 `WEB_PROVIDER_ERROR`，deadline 会成为 `WEB_SEARCH_TIMEOUT`，调用方取消仍是 `WEB_ABORTED`；系统不会通过无关模型重试。

共享 worker 仍会添加和删除运行级模型路由。WangH 的嵌入式模型目录会忽略这些全局 settings 与 adapter 广播，因为另一个 Run 的拓扑不能改变当前 Session 由 Host 持有的模型选择。独立 DSH 继续实时失效；嵌入式 Session 则在重连和显式目录加载时刷新。这样，一个用户发送 Prompt 不会再让所有在线用户的模型选择器进入加载状态。

## Testing

后端测试固定 DeepSeek 的 Chat Completions 协议、唯一中立搜索 composition 及其已授权共享网关路由。DSH 测试固定原生模型／工具序列化、仅 Anthropic 使用的相邻用户消息规范化、中立提供方选择、超时分类、有界传输重试和嵌入式目录失效。部署解析器通过 JSON-RPC／SSE fixture 和已配置 MCP 端点验证，候选环境端到端搜索流程则通过完整运行时验证可引用来源。
