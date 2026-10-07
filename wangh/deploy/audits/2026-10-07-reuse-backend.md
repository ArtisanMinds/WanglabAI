# 2026-10-07 后端职责与上游复用核对

本次范围：实际 DSH 对话请求、模型目录与授权、计费、自动／手动压缩、提示词和子代理。基于当前工作树、`dc220976f`（0.7.0）与本地 subproject 源码；没有调用付费模型或改写生产数据。上线状态由主发布记录决定，不能把本文的源码结论当作生产验证。

## 已确认并修正的升级遗漏

### 压缩预算确实被上游默认值覆盖

0.7.0 `compaction-basic/src/config.ts` 默认 `maxTokens=16384`。新版上游默认 `headroomTokens=65536`、`maxTokens=headroomTokens`；本地此前原样带入，并且 Chat／Work 的 compaction-basic 没有显式配置。这是一次有实际消费者的默认值回退，不是文件移动。

另一个差异是：新版 `resolveCompactSpec()` 将 `retainRatio=0.16` 乘以整个模型窗口减输出保留，而本地继续允许管理员设置较小的 `compactionThresholdTokens`。例如窗口 1,000,000、输出保留 128,000、触发阈值 220,000 时，原先会保留约 139,520 token。不能再说「设置较低压缩阈值就能让压缩后上下文同样变小」。

本次修复只修改两个实际产品预设：

- `wangh/dsh/packages/bundle/web-app/presets/minimal.patch.yml`
- `wangh/dsh/packages/bundle/web-app/presets/standard.patch.yml`

显式使用 `headroomTokens=16384`、`maxTokens=16384`、`retainTokens=20000`。摘要上限恢复原有值，20,000 保留预算直接沿用 Pi 的 `DEFAULT_COMPACTION_SETTINGS.keepRecentTokens`。继续使用当前会话模型；上游 pressure／output reservation、工具调用配对、失败不落 checkpoint 和取消机制保留。没有修改旧记录或加一套压缩引擎。

原生压缩的密文大小不能由 `max_output_tokens=16` 推断为 16 token；本地仍保存完整合法 compaction item，保留预算只限制显式保留的对话尾部。本次没有声称消除所有可能的原生密文开销。

### Flash 默认先前只覆盖普通 subagent

`standard.patch.yml` 已给普通 `subagent` 设置 Flash，但 `subagent_fork` 和工作流 `agent()` 未设置 child defaults。它们通过上游 `parentAgentOptionsForDelegation()` 继承最新父模型，可能继续使用昂贵父模型。这是确定的消费者遗漏。

本次：

- fork 复用原来普通子代理的 `agentOptions` 与 `parentProviderRoute` 配置；fork 仍继承已完成轮次，不改成 fresh spawn。
- 将已经存在的 `configuredAgentOptions()` 移到 `dsh-subagent/child-agent.ts`，普通子代理重新导出使用；工作流消费同一个函数，没有复制第二套路由规则。
- workflow-ptc 增加同名可选 child defaults，仅脚本未指定 provider/model 且使用所配置 backend 时应用。显式模型选择和其他 backend 的能力保持原有语义。
- 当前父模型、已有子代理及持久化格式不变；新 child 使用真实模型写入现有请求日志。跨模型 fork 的 native checkpoint 恢复继续由既有 `Session.resolveNativeContext()` 处理。

### Flash 搜索凭据遗漏

搜索工具随 Work 组合被 child 继承，但 Flash route 会寻找 `WANGLAB_SEARCH_<sha(parent-run-id-flash)>`，此前只创建父搜索凭据。复用父 token 也不正确，其签名 model 属于父会话。

本次 `HarnessRunExecutor._configure_provider()` 为当前已授权 Flash 路由签发独立搜索 token，复用 `harness_search_route_claims()`；`agent_run_id` 仍为真正父 run，`search_model_id` 为 DSH `deepseek-flash`，`search_child_model_id` 为授权公开模型 ID。每次 relay 重新查授权目录，并拒绝 header 与签名身份不一致。清理函数同时删除 child search ref。HostedSearchProvider 的子路由 URL 修复由搜索责任代理完成，不在此重复维护。

## 实际职责和可复用源头

| 功能 | 当前消费者／拥有者 | 已复用的上游 | 必须保留的本地区别 |
| --- | --- | --- | --- |
| 对话请求与工具序列化 | DSH `core/agent-loop/src/agent.ts` → `llm/llm-pi-ai`；Python `routers/agents.py` 转发 | `subproject/deepseek-harness` 同路径；Pi 各 provider serializer | BFF 只换授权模型映射、连接凭据并结算；不得再经过 OpenWebUI legacy middleware 改写同一请求 |
| 模型身份／能力 | `provider_models.py`、`harness_runtime._dsh_profile_overrides()` → DSH `catalog.ts` | Pi `packages/ai/scripts/generate-models.ts` 及当前安装目录 | 管理员公开 ID、catalog ID、wire model 分工；历史精确 `_wangh_alias_ids`；个人授权目录 |
| 推理档 | DSH `llm-pi-ai/src/catalog.ts` 和各 provider metadata | Pi thinkingLevelMap | Python 只保留显式部署 override；不能再按界面名称自造档位 |
| 当前价格展示 | `model_prices.project_price()`／`model_prices.json` | New API 的价格查询格式由本地消费 | 原价展示不乘倍率；这是本地产品契约 |
| 实际扣费 | `new_api_billing.py` → `CreditDeduct` 或 `_settle_relay_credit` → `Credits.add_credit_by_user_id_once` | OpenWebUI 账本框架；New API consume receipt | 同一 request ID 幂等、原始 quota、非图片 1.05、图片 1.00、中断后的 durable reconcile |
| 自动压缩 | `compaction-basic`、`token-meter`、`tool-result-pruner` | 新 DSH 引擎；Pi 的保留预算和摘要角色 | 管理员触发阈值、当前模型、摘要预算、GPT 原生 checkpoint 扩展 |
| 手动压缩 | `commands/execute /compact` → BFF `_handoff_scoped_compaction()` → durable Agent run → DSH `compactNow()` | DSH maintenance/command/compaction | 为多用户会话重新绑定有效模型凭据，沿用队列；不能直接在失效旧 run 上发模型请求 |
| 系统提示词 | DSH `system-prompt.assemble()` → `agent-loop` 的有效 `system/message` 与 visible tool schemas | 与 `subproject/deepseek-harness/packages/core/system-prompt/src/index.ts` 只有身份文本差异 | WangH persona、Chat／Work composition；工具注册与取消仍由原生作用域负责 |
| 子代理生命周期 | `dsh-subagent`＋原生 spawn/fork/in-process driver | 新 DSH 的 continuation、parent lineage、权限继承与 settle | 子模型经当前用户授权目录，run-scoped Flash provider，实际 child 计费 |
| 工作区和隔离 | WangH executor fs/subprocess bridge＋DSH sandbox 服务 | OpenTerminal 执行器与 DSH 原生 capability seam | 用户 Executor、工作区根、签名 run 身份不能替换为共享 Worker 的本地 fs/subprocess |
| 标题 | `routers/tasks.py`＋`harness_runtime` 启动 title task | OpenWebUI task 与现有本地适配 | `wanglab.patch.yml` 已禁用 DSH `session-title-llm`，防止同一标题两次生成／计费 |

本地 `subproject` 实际有 deepseek-harness、pi、open-webui、codex、OpenCodex、LiveAgent、DEEIX-Chat、open-terminal、terminals、opencode、plugin、skill，**没有 new-api 源码目录**。不能宣称已直接比对或复制本地 New API 服务内核；这里核对的是其调用与消费适配。

## 重点核对结论

### 计费没有理由另起实现

`billing_policy.model_cost_multiplier()` 只有 `new_api_billing.new_api_log_usage()` 一个调用入口；标准 token／图片单价目录不参与实际扣款。`new_api_billed_cost()` 使用收到时保存的 multiplier，缺字段的旧记录保持原金额。账本扣款使用 Decimal 与唯一结算键；pending receipt 不使用本地估价代扣。Responses／Anthropic／Gemini 原生 relay 与旧 completion wrapper 不同，但都消费同一 New API receipt；这不等于对一条 native 请求扣两次。

`reconcile_pending_relay_billing_once()` 从数据库 pending usage 继续，不依赖部署前内存任务。每次调用的真实扣费累积到会话，切换模型和分支不能再用当前模型单价重算历史。

现有图片免倍率通过 receipt `model_name` 的已知图片家族判断（`gpt-image-*`、`seedream-*`、`nano-banana-*`、Gemini image、Grok image）。已知 Sunburst 是 `gpt-image-2.5-sunburst`，可正确命中。若 New API 日志改为完全自定义、不能识别的图片别名，目前会按普通模型加倍率；这是待核对实际上游日志格式的边界，不能仅凭模型页勾选图片就宣称覆盖任何别名。没有证据显示当前已上线已知图片发生这个错误。

### GPT 原生压缩是本地扩展，不是整份 Codex 复制

`llm-pi-ai/src/native-compaction.ts` 使用 Pi 的 `convertResponsesMessages()`，实际发送普通 `/responses`、`stream:true`、`context_management:[{type:'compaction',compact_threshold:1000}]`。仅 GPT/Codex Responses 路由宣告此能力；1000 是专用请求用于触发服务端压缩的阈值，不是用户会话自动触发阈值。

完成后保存最新 compaction item 开始的返回 window，下一轮按相同模型/连接 replay identity 原样重放；切模型通过 durable sourceEventSeqs 恢复明文来源，不把旧密文发给另一提供方。HTTP 明确 unsupported 才回退同模型文本摘要；成功但缺密文不会紧接着再发一笔摘要请求。

当前本地 Codex 已有 `compact_remote_v2_attempt.rs` 的 `ResponseItem::CompactionTrigger`、世界状态与注解历史重建协议，和 WangH 对 New API 的兼容请求并非完全一致。它可作为语义参考，不能把内部 trigger 和状态格式直接替换公共网关请求。Python `/responses/compact` handler 仍保留协议兼容入口，但当前原生压缩消费者不走它；故不能通过「这条旧路由还在」认定新压缩仍发送旧失败请求。

其他模型继续同模型摘要，显式降低摘要思考档、对摘要输入及输出窗口校验、拒绝截断／空摘要，再由 DSH 写入 checkpoint。OpenWebUI 的 `context_compaction.py` 不能再叠加进同一 DSH 轮次，否则会多一个摘要拥有者和额外计费。

### 插件能力确实进入模型请求

DSH `system-prompt.assemble()` 收集 scope 的 section/context/toolProviders，进行确定性排序，再由 agent-loop 在请求前记录有效 system message 和 tools header。工具自身提供 schema、description、prompt section；技能发现也由既有 skill-filesystem/tool-skill 消费。无需再拼一份硬编码插件名单。

`wanglab.patch.yml` 的 `includeHarnessIdentity:false` 只取消固定 DSH 身份，不会关闭工具指导。standard/minimal persona 为 WanglabAI；Chat/Work 切换调用原生 preset 重组并重新应用保存的工具限制。关闭工具必须影响工具目录和执行权限，不能只改提示词文案。

Work 的 instruction discovery 明确止于 cwd，skill `includeUserRoots:false`、`projectRootMode:cwd`，避免从共享 Worker 家目录或其他对话父目录读入内容。独立 DSH 的全局 session-reference 在 WangH 被禁用；不能以“复用上游”为由恢复跨用户 session 解析。

## 仍需避免的重复和后续边界

- 不再增加模型 wire builder：`agents._openai_relay_payload()`／`_anthropic_relay_payload()` 已只替换 model；DSH 原生请求不进入旧 OpenWebUI context_budget。旧组件仍被兼容 API/标题等消费，不能因文件存在就整份删除。
- 不把价格表合并进 token accounting：显示价格和实际 receipt 的职责不同；当前模型适配中的 `NO_COST` 也不是免费扣费授权。
- 不把上游 persona、preset 的变化等同产品设置：模型目录默认归 OpenWebUI 用户设置，`persistSelectedModelAsDefault:false` 防止一次对话切模型改写共享 Worker 的默认值。
- 原生不支持、接口异常和取消是不同情况。不能把 400、502、断流全部无条件降级重试，否则可能加重费用与延迟。
- 工作流本身的 cooperative concurrency 与后端用户 Agent run 配额职责不同；本次没有凭代码存在就声称完成生产并发容量评估。
- 当前会话连接／目录重试风暴仍归 `conversation_failures` 责任代理；这份审计没有把镜像健康或上述定向通过冒称为该生产 P0 已解决。

## 本次验证边界

- 真实 Loader 的 shipped Chat/Work 压缩配置、spawn/fork Flash 子路由、显式模型保留与 workflow host 生命周期：4 个既有定向文件，62 项通过。
- `dsh-subagent`、`dsh-tool-subagent`、`dsh-workflow-ptc` TypeScript build 通过。
- 中英 workflow README 同步并更新配对记录。
- Python Flash 搜索 setup/鉴权/cleanup、搜索模型别名与模型思考策略：使用项目既有 conda `wanglabai` Python 和 conftest 隔离配置，3 个定向文件 55 项通过（3.06 秒）。首次 `.venv` 命令因缺 FastAPI 在收集阶段退出；未连接生产数据库或运行付费 API。
- 不包含生产模型调用、生产负载基准或部署结论；对应结果由发布主代理记录。

## 同文件夹共享视图的实证与修正

生产只读记录确认：同一个宿主 Folder 内，新建会话的执行根是 Folder 目录，移入的旧会话仍保留原私有执行根。因此仅更新 `Chat.folder_id` 不会让两个会话读取相同文件。此行为在当前 HEAD 的 0.7.0 代码中也存在，不应一概归为 0.8 回退。

本次复用 `folder_workspace_bindings`、`agent_files.WorkspaceScope`、原有批量目录读取器和 DSH `workspaceFiles` Remote。一个 Folder 的 Files 视图由其原目录与全部当前 owner／folder 成员的旧执行根组成；旧根以会话标题的目录入口显示，重名文件保持不同来源，不复制、移动或覆盖。原绝对路径继续作为 `@` 和模型文件工具的地址；浏览器资源使用独立虚拟路径，不能把它当成真实文件路径或改写 Session.cwd。

每次文件读取只重新投影当前 Folder 归属、会话标题与执行根，不加载 Chat.chat、完整 context_state 或原生历史。HTTP、保留的 WebSocket watcher、预览、下载和管理操作共用此解析；移出后旧入口不再列出，旧虚拟地址在调用执行器之前拒绝。尚未发送首条消息的已绑定 Folder 草稿只采用服务端已验证的选择，不为查看文件创建 Chat。Folder 更改与 session 的 Folder 元信息同事务保存，明确移出不再回退旧的默认值，native ID、执行根和历史保持不变。

原生文件预览沿用 DSH resource provider 与 Office 转换器；订阅仍用虚拟地址，变更帧的文件身份使用原始绝对路径以匹配上游 Follower。直接绝对引用的 watcher open 只在当前 Folder 来源校验成功后转换成同一虚拟地址，再由原 `ScopedStreams.admit` 校验，不放宽其他 stream 或 RPC。

模型工具现有 executor token 以 run 的 cwd 限定访问；它并非天然允许所有同用户目录。跨来源访问由现有能力签发适配解决，禁止修改已保存的 native cwd 或声称 Folder 是另一个用户账户的隔离边界。服务端选定根的验证复用 executor resolve／stat，拒绝根目录重定向，不新增生产 gateway 协议。
