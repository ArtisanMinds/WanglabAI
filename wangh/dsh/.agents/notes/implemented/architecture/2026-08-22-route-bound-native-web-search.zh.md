# Agent Note: 按路由绑定的原生 Web 搜索

Status: implemented

[English](2026-08-22-route-bound-native-web-search.md) | 中文

## 问题

`ctx.web` 过去只选择一个进程全局搜索提供方。WangH 的热共享 DSH worker 会并发执行不同用户与模型；若每个 run 都修改共享搜索 settings，同一会话的查询就可能通过另一会话的 protocol／model 发出。出厂提供方还把 Responses、Messages 和错误都写成 DeepSeek 专用语义，使 GPT 或 Claude 响应可能进入 DeepSeek parser，并产生误导性的 `no valid web_search_results document`。Gemini 也没有原生搜索 relay。

## 决策

`dsh-tool-web` 在工具执行入口只捕获一次最新的不可变 `request/header` provider／model 路由，并把同一个冻结路由附加到本次调用的每个查询。`ctx.web` 先选择通过 `supportsRoute()` 声明支持该精确路由的提供方。只有没有 route-aware provider 声明支持，或它返回 `WEB_SEARCH_ROUTE_UNSUPPORTED` 时，已配置的 `searchProvider` 才作为中立回退。

WangH Hosted provider 只声明支持 `wanglab-run-*` 路由。它解析操作级签名凭据，并针对管理员授权模型验证 family／protocol／model。`search_uses_run_model` 为 true 时，这些声明还必须与已捕获的会话路由完全相同；否则它们标识一个供不具备原生 Hosted 搜索能力的路由使用的管理员搜索模型。随后只发送一种协议原生请求：

- DeepSeek Messages：`web_search_20260209`，解析 `web_search_tool_result` 与引用。
- Claude Messages：`web_search_20260318`，解析 `web_search_tool_result` 与引用。
- OpenAI／xAI Responses：`web_search`、已完成调用证明与 URL annotation／action source；不要求自定义 JSON 文档，也不强制 reasoning effort。
- Gemini：`googleSearch`、`generateContent` 与 grounding chunk／support。

Chat Completions 与未知协议保留其精确路由。WangH 配置管理员搜索模型时，其独立的 family／protocol／model 身份会写入同一操作签名凭据，并且只用于搜索调用。没有该路由时，Hosted provider 会在网络发送前拒绝，base bundle 随后可使用明确配置的 Exa 中立回退。缺少回退凭据会产生结构化可用性错误，绝不会静默转为 DeepSeek 请求。DeepSeek 直连提供方只声明支持 `deepseek` 与 `deepseek-official` 路由。

WangH 通过 `/relay/runs/{runId}/v1beta/models/{model}:generateContent` 转发 Gemini Hosted 搜索。三种原生路由共用既有的签名 run 授权、管理员模型访问控制、非负余额准入、提供方连接解析与用量计费边界。搜索路由只存在于 token 中，不再修改共享 DSH settings namespace。

## 曾考虑的替代方案

**把所有提供方改写为一种 OpenAI 兼容搜索 payload。** 这会丢失提供方原生工具语义、引用、grounding 与缓存行为，并重复实现 DSH／pi-ai 已拥有的适配器。

**让所有会话继续使用一个管理员指定的 DeepSeek 搜索模型。** 这虽然省去协议工作，却破坏精确模型语义、产生误导错误，并让非 DeepSeek 流量进入 DeepSeek 专用解析。

**让每个查询分别读取当前模型选择。** 切换 selector 时，一个多查询调用可能跨模型执行。只捕获一次路由使整个工具调用保持为同一操作。

## 后果

并发用户与模型切换不会再串搜索路由。Hosted 错误会标明实际 protocol／model，而不是误写 DeepSeek。Responses 不会仅因网关省略自定义 schema 文档而失败，Gemini 会使用自身 grounding 响应。仅支持 Chat 的路由若要搜索，必须配置可用的中立提供方。

Hosted provider 当前位于 DeepSeek 搜索包中，因为该出厂插件已经持有 run-scoped credential 集成；其公开 provider id 与诊断均为厂商中立。以后移动包只是机械调整，不改变 service contract。

## 测试

契约测试固定路由捕获、多查询冻结身份、route-aware 选择、Responses／Messages／Gemini 并发隔离、中立回退与 DeepSeek 排除。提供方测试固定三种原生请求形状、各协议来源解析、精确模型验证、Responses 不硬编码 reasoning effort，以及发送前拒绝。后端测试固定签名 Gemini 路由选择与 `googleSearch` 请求体原样转发。
