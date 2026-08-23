# @deepseek-ai/dsh-web-search-deepseek

[English](README.md) | 中文

用于 harness [web 能力 seam](../web/README.md)（`ctx.web`）的搜索提供方。本包保留 [DeepSeek](https://deepseek.com) 直连提供方，并为 Claude Messages、OpenAI／xAI Responses 和 Gemini 注册按路由绑定的 WangH Hosted provider。DeepSeek 会话保持官方 Chat Completions 适配器；该路由没有 Hosted Search 文档，因此会让出到配置的中立提供方，而不会借用 Claude 的协议。

Hosted provider 只接受 `wanglab-run-*` 路由，并在发送前把签名 token 中的 family、protocol 与 model 和不可变工具请求逐项核对。因此，受支持的会话模型使用自己的原生 Hosted Search 工具；不受支持的 Chat Completions 路由会向 `ctx.web` 返回 `WEB_SEARCH_ROUTE_UNSUPPORTED`，再由 seam 选择配置的中立提供方。任何请求都不会从一种模型协议进入另一种协议的解析器。

这是一个**实现**包：它向 `ctx.web` 注册一个提供方，通过可选的 `ctx.credentials` seam 为每次搜索解析凭据，若存在发起请求的 agent（智能体）会话，还会在其中记录该辅助请求，且不注册面向模型的工具。与 `@deepseek-ai/dsh-llm-deepseek` 一样，它是函数／命名空间插件（`inject: ['web']`）。两种协议格式都是提供方私有细节，并不使该提供方依赖 `ctx.llm`。

## 与专用搜索端点的区别

Exa 和 Perplexity 提供专用搜索端点，DeepSeek 则没有。该提供方会发起一次携带 `web_search` 服务器工具的完整模型调用，因此一次搜索会产生完整模型轮次的延迟与 token 开销。Anthropic Messages 直接返回 `web_search_tool_result` 块；OpenAI Responses 必须先包含已完成的 `web_search_call`，再通过严格的 `web_search_results` JSON Schema 返回来源。提供方只解析 JSON，绝不从普通正文中抓取 URL。

**证明与回退**：Hosted Messages 必须包含 `web_search_tool_result` 块，Responses 必须包含已完成的 `web_search_call`，Gemini 必须包含 grounding metadata。有效响应若缺少原生搜索证明，会以 `WEB_SEARCH_ROUTE_UNSUPPORTED` 让出该路由，由 `@deepseek-ai/dsh-web` 使用管理员配置的中立搜索提供方。HTTP、凭证、超时、文档损坏等真实 provider 故障仍会直接报错。

它复用 `DEEPSEEK_API_KEY` 凭据引用（不增加密钥），但**不会**复用 `$DEEPSEEK_BASE_URL`：搜索端点使用 Anthropic 兼容基址（`https://api.deepseek.com/anthropic/v1`），不同于 LLM（大语言模型）适配器使用的 chat-completions 基址（`https://api.deepseek.com`）。已挂载的凭据服务具有权威性；没有该服务时，提供方会回退到启动进程的环境变量。每次搜索都会解析该引用，因此在 Web 的 Models 页中存储或轮换的密钥无需重启，即可用于下一次调用。

## 配置

| 配置键 | 默认值 | 含义 |
|---|---|---|
| `apiKey` | 未设置 | DeepSeek API 密钥字面值。优先使用 `apiKeyEnv`，避免密钥进入配置；非空字面值优先。 |
| `apiKeyEnv` | `DEEPSEEK_API_KEY` | 每次搜索都会通过 `ctx.credentials` 解析该凭据引用；没有该 seam 时则从进程环境解析。值缺失时，调用以 `WEB_PROVIDER_CREDENTIAL_MISSING` 失败。 |
| `baseURL` | `https://api.deepseek.com/anthropic/v1` | 端点基址；所选协议会追加 `/messages` 或 `/responses`。缺省时回退到任一环境层中的 `$DEEPSEEK_SEARCH_BASE_URL`。无法解析时提供方不可用。 |
| `protocol` | `anthropic-messages` | 提供方协议格式：`anthropic-messages` 或 `openai-responses`。 |
| `model` | `deepseek-v4-flash` | 提供方模型名称。 |
| `apiVersion` | `2023-06-01` | `anthropic-version` 标头值。 |
| `maxTokens` | `4096` | 辅助请求生成 token 的正整数上限。 |
| `maxUses` | `5` | 每次辅助请求调用原生搜索的正整数上限。 |

```yaml
- id: web-search-deepseek
  name: '@deepseek-ai/dsh-web-search-deepseek'
  config:
    apiKeyEnv: DEEPSEEK_API_KEY
    baseURL: https://gateway.internal/anthropic/v1
```

上面的条目是 `web-search-deepseek` Settings 段的 base 层：叠加其上的用户层会作用于**下一次**搜索，因为提供方是按次投影该段，而不是在注册时固化它。因此端点或模型变化时，seam 的提供方选择不会闪断。`apiKey` 带有 `role('secret')`，所以它在任何一层都不会出现在 `describe()` 响应中——配置表层只能知道 credentials 领域是否为 `apiKeyEnv` 所命名的引用持有值，而无从知道某一层是否带着字面密钥。

## 映射

按路由绑定的 Hosted provider 分别解析各协议的原生证据：Messages 的结果块与引用、Responses 的已完成搜索调用及 URL annotation 或 action source，以及 Gemini 的 grounding chunk 与 support。它不要求自定义 Responses JSON 文档，也不会强制设置 reasoning effort。面向用户的错误会标明实际 protocol 与 model，或统一写作 `Hosted search`；不会把 Claude、GPT 或 Gemini 的失败错误标成 DeepSeek。

该提供方不信任 DeepSeek 生成的答案正文作为 `content`，因此省略 `content`。Messages 映射 `web_search_result` 条目及按 URL 标识的引用摘录；Responses 只映射已完成搜索之后输出的严格 JSON 文档。两条路径都会验证 HTTP(S) URL 并按 URL 去重，空的可选字符串不会进入结果。

结果按 URL 去重，因为一次请求可能在多次搜索中呈现同一页面。DeepSeek 公开 `maxUses` 而非结果数量旋钮，因此 seam 会强制执行 `maxResults`：截断 `sources[]` 并设置 `truncated`。

提供方失败变为 `WEB_PROVIDER_ERROR`；调用方取消变为 `WEB_ABORTED`。HTTP 重定向会在接触 `Location` 目标前被拒绝，并以 `WEB_PROVIDER_ERROR` 呈现。

## 请求日志

发送前，DeepSeek 直连搜索追加 `web/deepseek-search-llm-request`，按路由绑定的 Hosted 搜索追加 `web/hosted-search-request`。两者都记录不含密钥的精确端点与请求体；Hosted 事件还会记录实际 protocol 与 model。事件不包含标头和凭据。发出前的凭据失败或取消不会创建事件；发出后的 HTTP 或响应失败仍会保留本次尝试。

## 模型体验

### 辅助 DeepSeek 搜索请求

#### 模型看到的内容

Messages 会发送 `Perform a web search for the query: <query>` 与一个原生 `web_search` 定义；Responses 会发送查询、一个原生搜索定义及严格的来源 schema。两种辅助请求都不会进入会话模型上下文。

#### Token 影响

每次搜索都会产生独立的提供方输入与输出 token；`maxTokens` 限制生成输出，`maxUses` 限制原生搜索次数。

#### KV Cache 影响

与会话请求缓存相互独立。辅助指令与原生工具定义可以形成稳定前缀，但查询或模型路由的每次变化都会阻止从首个差异起的复用。

### 间接的会话工具结果

#### 模型看到的内容

通过 [`dsh-tool-web`](../tool-web/README.md)，会话模型会看到从经过验证的结构化结果中去重后的 URL、标题、日期与 snippet；提供方正文不会作为答案受到信任。缺少凭据、取消、传输失败、缺少原生搜索证明、结果 JSON 无效、URL 无效及 HTTP 错误都会保留为明确的提供方错误。错误包装属于消费方。

#### Token 影响

注册不会直接产生会话 token。结果 token 随返回源与 snippet 增长，随后 seam 会强制执行请求的源数量上限。

#### KV Cache 影响

仅追加；新可见内容位于可复用请求前缀之后，不会使现有 KV Cache 条目失效。

## 已知限制与暂缓事项

- **一次搜索需要完整的模型轮次**：会产生延迟与生成 token，并且最多执行 `maxUses` 次服务器侧搜索；DeepSeek 不公开专用检索端点。
- **Responses 来源是模型输出的结构化数据**：提供方要求原生搜索已完成并严格验证 JSON，但省略原生结果块的网关无法为每一条来源提供 Messages 路径同等强度的溯源信息。
- **动态凭据的可用性在操作内部解析**：同步的 `available()` 约定可以确认解析器存在，但无法查询异步凭据存储。因此，选中的无密钥提供方会使搜索以 `WEB_PROVIDER_CREDENTIAL_MISSING` 失败；稳定的 `web_search` schema 仍保持注册。调用方取消在本地与该预检存在竞态，但无法强制任意凭据后端自行停止工作。
- **超量返回的源仍消耗 token**：协议没有结果数量旋钮，`maxResults` 只能由 seam 在事后截断。
- **未引用的结果没有 `snippet`**：只有 `text` 块中的引用（`cited_text`）匹配其 URL 时，源才会获得 snippet。
