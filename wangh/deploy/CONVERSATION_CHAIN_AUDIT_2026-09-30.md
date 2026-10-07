# 对话链路与职责审查

审查日期：2026-09-30。范围是当前 WanglabAI 对话、历史、渲染、模型路由、工具执行、压缩、计费和预览的源码及定向测试。本次不是 DSH 整体升级，也不修改版本说明。下面明确区分已存在的实现、本轮修正和后续项目。

## 职责与数据归属

| 内容 | 负责实现 | 数据来源及边界 |
| --- | --- | --- |
| 登录、用户、设置、模型管理、侧栏与聊天标题 | OpenWebUI 外壳及 WangH 后端 | 用户设置与聊天目录存 PostgreSQL；标题只有 OpenWebUI 一个生成入口 |
| 对话正文、思考、工具卡片、输入与模型选择交互 | DSH `ui-conversation`、`ui-model-selection` | OpenWebUI 的 `Chat.svelte` 只挂载 `DshSurface`，没有同时挂旧 Messages 正文 |
| 正文、排队消息、分支、压缩检查点 | DSH Session 事件日志与投影 | WangH 保存会话绑定和管理检查点，原生对话不再逐块回写旧 `chat.history` |
| 历史分页、重连恢复、增量状态 | DSH client runtime 与 host apiproxy | 同一日志来源；首批和向上加载按轮次保护边界 |
| 模型选择的权限、别名、管理员参数 | WangH 模型目录与 `harness_runtime` | 管理员选择的连接决定请求协议；目录提供对应模型的能力，不根据名称擅自更换连接 |
| 模型请求序列化、思考参数与缓存字段 | DSH `llm-pi-ai` / Pi | 不另建一套普通模型对话循环；图像接口由明确的 image adapter 处理 |
| 任务接收、租约、取消、恢复、用户并发 | WangH `AgentRun`、dispatcher、`HarnessRunExecutor` | PostgreSQL 是任务状态的依据；本地 dispatcher 与 Redis worker 是互斥部署路径 |
| 模型工具循环、排队/插话及压缩 | DSH agent-loop 与插件 | WangH 准入和账单不接管 DSH 的工具调度或历史重建 |
| 文件、命令、终端的实际执行 | 用户 Executor / OpenTerminal，配合 DSH 工具权限 | WangH 校验用户、聊天、工作区；执行环境落实 sandbox，不仅隐藏按钮 |
| 渠道选择与上游回执 | New API | WangH 使用精确 request ID 取得真实消费记录，不能按近似时间或 token 数猜测费用 |
| 积分扣除、账单和统计费用 | WangH Credits / AgentUsage / billing summary | 扣费幂等；前端单轮与整体统计消费同一份汇总，不自行按单价重算 |
| 文件预览 | DSH 预览界面 + 共用转换库/Executor Office 转换 | 主对话和只读查看共用本轮抽出的桥接；权限、转换、展示各自有明确归属 |

入口依据：[Chat.svelte](../../src/lib/components/chat/Chat.svelte)、[DshSurface.svelte](../../src/lib/components/chat/DshSurface.svelte)、[wanglab.patch.yml](../runtime/wanglab.patch.yml)。部署补丁禁用了 DSH 独立模型设置、原生标题生成及独立工作区，并设定 `persistSelectedModelAsDefault: false`，避免重复的配置入口和标题请求。

## 普通对话的完整路径

```mermaid
flowchart TD
    Shell[OpenWebUI 外壳：账户、导航、设置] --> UI[DSH 对话界面]
    UI --> Gate[WangH：会话归属、模型授权、余额、幂等准入]
    Gate --> Run[AgentRun 与 dispatcher]
    Run --> Harness[HarnessRunExecutor]
    Harness --> DSH[DSH Session / agent-loop]
    DSH --> Pi[llm-pi-ai：请求序列化]
    Pi --> Relay[WangH relay：当前任务鉴权]
    Relay --> NewAPI[New API 与上游模型]
    NewAPI --> Relay
    Relay --> Pi
    DSH --> WS[聊天范围内的 WebSocket 事件]
    WS --> UI
    DSH --> Management[WangH 管理投影与恢复检查点]
    NewAPI --> Receipt[按 request ID 匹配消费回执]
    Receipt --> Credits[幂等扣费与统计汇总]
    Credits --> UI
    DSH --> Tools[工具权限与用户 Executor]
```

浏览器和管理执行器都订阅 DSH，但目的不同：浏览器呈现正文，执行器记录运行、工具、用量和恢复状态。它们不各自调用一遍模型。原生对话的 `_emit(done=False)` 只做管理检查点，不生成旧版正文流；最终 `chat:completion` 保留通知和 API 兼容用途。

源码入口：[`_handoff_scoped_prompt`](../../backend/open_webui/routers/dsh_web.py)、[`LocalAgentDispatcher`](../../backend/open_webui/utils/local_agent_dispatch.py)、[`_execute_agent_run`](../../backend/open_webui/main.py)、[`HarnessRunExecutor`](../../backend/open_webui/utils/harness_runtime.py)、[relay](../../backend/open_webui/routers/agents.py)。

| 情况 | 已核对的处理 |
| --- | --- |
| 新消息、重试同一提交 | 浏览器 rpcId 贯穿准入和 DSH；稳定消息 ID 与持久任务幂等避免重复提交 |
| 回复中排队或插话 | 转交当前 DSH Session，不新建第二个 AgentRun；仍检查余额和归属 |
| 切换模型后发送 | 等当前模型的任务退出，再建立新模型任务；旧任务凭据不扩权给新模型 |
| 修改历史后重新发送 | DSH 生成替换分支，准入成功后才发布新的聊天绑定 |
| 创建分支 | DSH 建立子日志，WangH 保存新聊天的归属、工作区和 worker 绑定，不用旧 `chat.history` 拼接 |
| 主动停止 | WangH 记录取消，DSH 取消实际执行；租约和取消轮询保障断连后的收敛 |
| 正常结束、停止、失败 | `execute_harness_run` 的 finally 关闭侧栏活动状态；dispatcher 完成最终任务状态 |
| 服务重启 | 任务租约过期后恢复；部署退出与用户点击停止分别处理 |
| 压缩 | DSH 负责触发、摘要/原生检查点、近期上下文及失败保护；原始日志仍保留 |

结束后的 1 秒排队宽限用于处理“结束事件已到、后续排队消息紧随到达”的竞争，不能只为缩短转圈时间删除。API 路径仍消费 `response.delta` / `response.completed`，也不能直接删掉兼容事件。

## 模型、压缩与计费

**模型身份。** 目录、执行和 relay 现在共用 `_catalog_provider_for_model` / `_catalog_model_id`；模型分组只是展示信息，不拥有另一条请求路由。显式元数据有统一优先级，兼容 snake_case、camelCase 和嵌套 `dsh`。图像模型可以显示提供方，但不继承普通文本模型的能力。

**压缩。** 当前 GPT/Codex Responses 路由由 `llm-pi-ai/native-compaction.ts` 发往 `/responses`，使用 `context_management` 获取加密检查点；并非继续调用 `/responses/compact`。是否触发由 DSH 和管理员配置的上下文阈值决定。普通摘要仍使用当前模型，选择可用的较低思考档，预算结合模型输出限制和剩余上下文；截断摘要不会替换有效检查点。上游明确不支持原生能力时才走文本摘要，成功响应缺少检查点时不会无条件再发一次付费请求。测试不等于每条上游渠道都已实测支持该协议。

依据：[native-compaction.ts](../dsh/packages/llm/llm-pi-ai/src/native-compaction.ts)、[compaction config](../dsh/packages/compaction/compaction-basic/src/config.ts)、[summarizer](../dsh/packages/compaction/compaction-basic/src/summarizer.ts)。

**费用。** [NewAPIBillingResolver](../../backend/open_webui/utils/new_api_billing.py) 合并同一入口和凭据的并发查询，并按 request ID 缓存回执；[Credits](../../backend/open_webui/models/credits.py) 和 [AgentUsage](../../backend/open_webui/models/agents.py) 防止同一回执重复记账。停止、失败后补齐、编辑和分支都不能抹去已发生的花费。现有 [billing_policy.py](../../backend/open_webui/utils/billing_policy.py) 是倍率唯一入口：生图 1，其他 1.05；模型目录单价保持上游原价。本轮未改价格或倍率。

**统计。** [StatsLine](../dsh/packages/client/ui-conversation/src/client/chat/StatsLine.tsx) 获取整个会话的账单汇总，共用 billing store 供单轮查看。输入、缓存读取、缓存写入分别统计；上下文占用来自 token-meter，费用来自结算账本，两者不能混成同一缓存或通过界面可见消息数推算。pending 轮询按 1、2、4、5 秒退避，已结算时停止。

## 已存在的对话优化

| 位置 | 当前实现 | 保留的原因 |
| --- | --- | --- |
| OpenWebUI 打开聊天 | `openNativeChat` 轻量绑定；正文由 DSH 加载 | 避免同时读取旧版全文历史 |
| DSH iframe | 同语言下常驻，聊天切换使用 rebind | 避免切聊天或切模型时重新加载整套前端 |
| 侧栏状态 | Socket.IO 推送 + 单一 `chatState` 调度器；活动状态约 15 秒兜底，批量最多 256 项 | 避免每行独立轮询；修订号拒绝过期结果 |
| 历史 | 以 50 条消息、至少 2 轮为目标，上限 500 条保护轮次；向上分页 | 不是每次拉完整日志，也不是硬截断到 50 条 |
| 服务端历史定位 | 根据 seq 二分定位分页起点 | 避免每页先复制整份历史 |
| 流式通知 | delta 按动画帧合并，结构事件按微任务合并，无订阅时延迟重建 | 避免每个 token 都重建所有状态 |
| 消息行与滚动 | 稳定 key、逐节点更新、rAF 调度；侧栏拖宽时暂停测量并恢复锚点 | 保留当前排版及滚动行为 |
| Markdown/公式 | DSH 的 `MarkdownText` / ui-primitives 负责正文；复制处理在点击时运行 | 没有让 OpenWebUI Markdown 再渲染同一条正文 |
| 下载/预览 | 鉴权代理与 Range 下载；Office 转换与前端展示分工 | 不需要重新创建另一套文件服务 |

依据：[chatState](../../src/lib/utils/chatState.ts)、[Session](../dsh/packages/client/runtime/src/client/sessions/session.ts)、[notifier](../dsh/packages/client/runtime/src/client/sessions/notifier.ts)、[ChatView](../dsh/packages/client/ui-conversation/src/client/chat/ChatView.tsx)、[AssistantMarkdown](../dsh/packages/client/ui-conversation/src/client/chat/AssistantMarkdown.tsx)、[clipboard-html](../dsh/packages/client/ui-primitives/src/clipboard-html.ts)。独立文件弹窗仍可使用 OpenWebUI 原有预览组件，这属于另一个展示场景，不是正文的重复订阅。

## 本轮落实的去重

1. **模型解析共用。** 删除 `dsh_web.py` 与 `agents.py` 中重复的提供方/native ID 解析，改用执行链路的现有 resolver。补测了六类元数据位置及优先级、图像能力隔离，避免选择器认识模型而 relay 发送错误 ID。
2. **流式事件不再积累整份副本。** `_session_event` 原来逐条 deepcopy 事件并留到整轮结束；现在只保留当前事件的来源信息，不留正文和工具 payload。持久日志、重放去重、seq/time/关联来源及完成事件保持原有语义。测试包含 2,000 个增量、正常/停止/失败、来源字段持久化及重复事件去重。
3. **文件预览桥接统一。** 主对话与只读查看改用 [dshOfficePreviewBridge](../../src/lib/utils/dshOfficePreviewBridge.ts)，继续使用现有 `OfficePreviewCache`、DOCX/PPTX 转换器和请求校验。只读查看补齐转换缓存；两个格式共用两项并发限制，每个格式沿用 16 MiB 保留缓存上限。不同窗口实例各自持有缓存；切聊天、重载和销毁时统一清理。补测来源/工作区校验、重复请求、缓存重用、失败重试，以及旧请求完成不能删除新请求的竞争。

本轮没有新增正文渲染器、设置项或长期预览服务。前端样式与展示结构不变。

## 尚需处理或测量的项目

| 优先级 | 位置与现象 | 下一步应由谁处理 |
| --- | --- | --- |
| P2 | `StatsLine` 的请求异常只记录日志，不主动重试；静止页面可能等到状态变化才更新费用 | 在现有 billing 查询控制器中加入有界退避和恢复，不能另起每气泡轮询 |
| P2 | `ChatView` 当前是分页与增量渲染，已翻出的历史节点仍会累积 | DSH 会话视图先做长历史 trace，再选择可见窗口裁剪或虚拟列表，并验证定位、公式、代码编辑与滚动锚点 |
| P2 | 正常结束仍查询子代理目录，即使本轮没有启动子代理；目录 1 秒、补充投影预算 1.25 秒 | `HarnessRunExecutor` 基于实际子代理状态决定是否刷新，保留既有子代理的管理记录；这些是超时预算，不是每轮固定增加的延迟 |
| P3 | 完成通知和 `execute()` 返回分别读取一次 usage totals | 评估共用同一次结算快照，必须保留延迟回执的后续更新 |
| P3 | `dsh_web.py` 的部分同步数据库读取位于 async 路径 | WangH 侧先测耗时，再将必要读取批量化或移到线程；不能把权限检查挪成仅前端执行 |
| P2 | 关联前端类型检查仍有 41 个错误，涉及 12 个本轮未改动文件 | 单独清理旧 Markdown、公共弹窗及表格类型问题；不能将当前仓库描述为类型检查全绿 |

这张表不是已实施清单。本轮没有真实多用户负载 trace，因此不提供未经测量的百分比加速结论，也不把分页描述成完整虚拟列表。

## DSH 整体升级边界

当前移植底座为 `0.1.0-rc.10`、会话格式 0；本地上游参照为 `0.2.0-rc.2`、会话格式 4。逐项回迁与整体升级是两件事。整体替换必须同时适配 Session 日志、客户端/host 事件协议、WangH 的原生对话绑定、计费回执、权限和恢复流程，不能只更新版本号或 npm 依赖。

参见 [UPSTREAM_REVIEW_0.7.3.md](UPSTREAM_REVIEW_0.7.3.md)。后续升级仍保持上面的职责划分，不重新开启 DSH 原生标题任务、另一套模型管理或旧版全文正文同步。

## 验证证据

| 检查 | 结果 |
| --- | --- |
| 后端链路基线，准入、压缩、分支、终端权限、计费、历史、模型等 | 264 passed |
| 本轮模型身份/流式修正及相关协议、推理、别名、payload 回归 | 205 passed |
| dispatcher、任务状态、API、流结束、清理、新 API 回执、积分、用量 | 98 passed，2 subtests passed |
| OpenWebUI `chatState` 与 surface | 34 passed |
| Office 共用桥接、缓存与 surface | 31 passed；与上一行有重叠，不累加成独立测试总数 |
| DSH Session、notifier、partial、manager、ChatView、原生压缩 | 6 个文件，204 passed |
| DSH 排队、统计、权限确认 | 3 个文件，40 passed |
| 两个修改过的 Svelte 组件 | client/server 编译通过，0 warnings |
| 关联 Svelte/TypeScript 检查 | 本轮修改文件无错误；12 个未改动文件共 41 个错误，检查整体未通过 |
| 修改文件空白检查 | `git diff --check` 通过 |

日志位于 `/home/wanglab/.cache/wanglabai/chain-audit-20260930-*.log`。后端测试在禁网临时容器中挂载当前源码执行；没有真实付费模型请求。尚未做 Word 多版本实机验证或浏览器多用户负载测试。

生产只读检查时，WebUI 与四个 DSH worker 均健康。检索最近 45 分钟可见容器日志未发现 Python traceback、HTTP 5xx 或模型凭据错误；有一次来源校验拒绝记录，worker 在该窗口没有输出日志，不能据此推断所有用户请求都经过压测。

本轮审查修正尚未构建镜像或部署。生产保持 `0.7.3-20260930-133128`，`VERSION_NOTES.md` 未被本轮修改。
