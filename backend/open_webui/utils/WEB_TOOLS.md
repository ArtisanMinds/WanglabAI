# Search and Fetch

In **Administration → Settings → Connections → Search**, choose an existing
New API connection and enable Search and Fetch
independently. Search defaults to off and Fetch to on; an explicit saved off
setting is preserved, and neither tool is available without a selected valid
connection. A single available connection is preselected when opening the
source settings UI and still requires saving. The saved API key remains on the
backend. Shared protocol slots with the same endpoint and credential appear
once; reordering connections cannot change the selected credential.

Use New API with `/v1/tools/search` and `/v1/tools/fetch` support (verified
against `v1.0.0-rc.49`, revision
`48a6c87f9e7757fdc58e5be9bcb4f8281ad0dfd0`). Add `deepseek-search` and
`deepseek-fetch` to enabled official DeepSeek channels and to the connection
token's model limits if applicable. No chat-model entries or additional saved
API keys are needed. Models have no Search or Fetch settings; legacy model
flags are ignored. Chat has one Search switch, initially on, that controls both
tools and preserves the session's saved choice. Work always requires both tools
in the backend and exposes no user switch; returning to Chat restores its saved
choice. Tool execution uses the shared service connection configured above.

New API owns the service prices. Settings and the market's **Search services**
section read the selected connection's `/api/pricing` on demand. The price
cache lasts 30 seconds and shares concurrent reads; price lookup never runs
when opening a conversation or admitting a run. Unsupported price expressions,
uncertain groups and lookup errors display **Price unavailable**. The supported
fixed request expression is `tier("request", fixed(number))`. There is no second
local tool-price editor. For example, an upstream price of `0.0125` with group
ratio 1 displays `0.0125 per request`.

The exact consume receipt owns the charge: `new_api_quota / 500000`, with tool
multiplier 1. A receipt with quota `6250` costs `0.0125`; chat-model multipliers
and cached display prices do not enter this calculation. Each nonempty
successful HTTP request has one receipt. Distinct search queries and new HTTP
retries can each consume a request; result count does not change the call count.
Replaying the same request ID never deducts twice. Price changes apply through
each new receipt, without repricing settled bills.

Empty HTTP 200 responses are terminal and free; New API refunds them without a
consume row. Errors do not trigger a chat fallback. A response lost after
headers retains its request ID for reconciliation, and no deduction occurs
without its consume receipt. The existing conversation fee details show each
tool's successful billed request count and cost. Those lines break down the
existing total; they add neither tokens nor a second charge.

Removing a connection disables its tools. Legacy connections without an
explicit stable ID require reselection after key rotation. Unresolved receipts
keep their original opaque connection reference.

## 搜索与抓取

在 **管理面板 → 设置 → 连接 → Search** 中选择已有 New API
连接，分别启用搜索、抓取；搜索默认关闭，抓取默认开启，已有明确关闭设置保留。
未选定可用连接时不授权工具。只有一个可用连接时设置页预填，仍需保存；复用后台
保存的密钥。为官方渠道添加
`deepseek-search`、`deepseek-fetch`，若令牌限制模型也需允许这两个 ID。
无需创建聊天模型或重复连接。模型不配置搜索或抓取，历史模型字段不再生效。
Chat 只有一个默认开启的搜索开关，联动搜索与抓取，并保留会话中保存的选择。
Work 在后台固定启用两个工具，不提供用户开关；切回 Chat 恢复原有选择。
工具执行统一使用上面配置的服务连接。

价格由 New API 唯一维护。设置页与市场模型信息的 **搜索服务** 区块按需读取
同一连接的最新每次价格，缓存 30 秒并合并并发读取；打开对话不查询价格。
读取失败、无法确认分组或无法解析定价时显示“价格暂不可用”。没有第二个本地
单价编辑入口。例如 New API 配置为 `0.0125` 且分组倍率为 1，页面显示每次
`0.0125`，回执 quota `6250 / 500000 = 0.0125` 即实际费用，不叠加聊天倍率。

每个成功且非空的 HTTP 请求分别计次，相同回执不重复扣费；结果条数不影响
次数。空 HTTP 200 免费终结，错误不回退聊天接口。响应丢失时仅凭权威 consume
回执结算，不估算扣费。现有对话费用明细展示工具成功计费次数和费用，属于
总费用的拆分，不计入 token，也不再次加总。连接重排不切换密钥。
