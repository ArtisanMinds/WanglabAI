# 2026-11-06 对话视图、子智能体模型与模型目录修复审计

本轮处理编辑重发跳动、子智能体模型路由、模型重复注册、新增对话与绘图模型配置、重试保留内容、svelte-check 报错，以及协调者追加的 DSH 同步提案、host tsc 报错和空闲重连遮罩。没有修改 VERSION_NOTES.md 与 compose.json，没有构建镜像、操作容器或部署，没有调用付费模型。

## 1. 编辑重发后视图跳动

根因：`_wangh/edit` 分叉出新 Session 后，宿主重绑 iframe，新 Session 打开时 `reading.restore()` 找不到保存位置，退回 `followTail()`，滚动容器跳到底部；被编辑的气泡离开原来的屏幕位置。

修复：

- 新增 `packages/client/ui-chat/src/client/chat/edit-landing.ts`：`captureEditLanding`（:18）在发出编辑前记录被替换气泡相对滚动容器的偏移和轮次，`takeEditLanding`（:36）只交付一次。
- `embedded-message-edit.ts:52` 在派发重绑事件前调用 `captureEditLanding`。
- `use-chat-scroll.ts:97` 新 Session 打开时取出落点，`use-chat-viewport.ts:435 pinEditedTurn` 与 `:456 applyPin` 用列底部留白把新的同轮用户行固定在原偏移；新内容足够长后留白归零并释放，之后照常跟随流式输出。`use-chat-scroll.ts:106` 用户自己再次发送时释放固定。
- 编辑路由和按钮不检查 chat.edit；只有最新一轮用户消息可编辑（沿用既有规则）。

## 2. 子智能体模型

根因：子智能体只按固定顺序取第一个已授权路由，用户无法保存自己的默认子智能体模型和思考等级。

修复：

- `backend/open_webui/utils/harness_runtime.py:443 user_subagent_preference` 读取 `settings.wangh.subagent_model`；`:461 order_subagent_routes` 只在该模型属于本用户已授权路由时把它排到第一位，并只在第一条路由上附带 `reasoningEffort`；`:2920` 写入 binding。
- `backend/open_webui/models/users.py:968 update_wangh_subagent_model_by_id` 行锁更新，只改这一项，`model=None` 清除。
- `backend/open_webui/routers/agents.py:3139/3145` `GET/PUT /api/v1/wanglab/agents/subagent-model`。PUT 对未授权模型、该模型不支持的等级、未选模型却设等级分别返回 400。
- DSH：`subagent/subagent` 的 `SubagentModelRoute` 增加可选 `reasoningEffort`；`tool-subagent/src/index.ts:508` 默认子路由带上保存的等级，策略记录只保留路由 id；`workflow-ptc/src/index.ts` 同样映射；`session-controller/src/types.ts` 同步类型。
- 前端：`src/lib/components/chat/Settings/SubagentModel.svelte` 挂在 PersonalModels 顶部，两个下拉框（模型：自动 + 已授权模型；思考等级：模型默认 + 该模型支持的等级）。en-US 与 zh-CN 各增加 9 条文案。
- 跨用户：偏好存于各自 user.settings，路由排序在每次绑定时按当前用户授权重算；relay 每次调用仍复核授权。已保存模型被撤销授权时回退到第一个可用路由，设置页提示"已不可用"。

## 3. 模型重复注册

根因有三处，都在源头修复：

- `backend/open_webui/utils/models.py:147-185`：没有 base_model_id 的托管行（显示别名或 catalogModelId 指向原生 id）在 id 与供应商行不同时被追加，供应商行仍保留，同一原生模型出现两次。现在按 (created_at, id) 排序，最早的别名认领它指向的供应商行并原地替换；按 id 精确匹配的托管行优先，其他别名不再重复认领。停用该别名时供应商行一起隐藏。原生 id 仍保留在查找表中，base_model_id 指向原生 id 的预设照常解析。
- `src/lib/utils/model-connections.ts:126 mergeManagedConnectionModels`：两个连接行可能映射到同一托管记录，输出重复 id。现在每条托管记录只归属一行（精确 id 先认领，其次原生 id、显示名，按行序），输出 id 去重。
- `wangh/runtime/ensure-provider-config.py:348`：字典形式的 models 只比较键名，键是显示别名时与迁移行的原生 id 永远不相等，每次启动追加一行。现在同时比较每行的原生 id。已用旧代码复现（第二行 `gemini-3.8-flash` 被追加），新代码幂等。

## 4. 新模型与绘图模型配置

- 价格：model_prices.json 中 gemini-3.8-flash、grok-4.7、gemini-4-argon、gpt-6.1-sol、claude-sonnet-5-5、deepseek-flash、gpt-image-2.6-flare、nano-banana-2.1 均有条目。
- 思考等级：compose 中 `WANGLAB_MODEL_REASONING_OVERRIDES` 与 pi-ai 已安装目录一致——google/gemini-3.8-flash 为 low/medium/high（目录同），xai/grok-4.7 为 low/medium/high/xhigh（目录同）。gemini-4-argon 不在已安装目录中，覆盖项是它唯一的等级来源，与 gemini 路由约定相符。gpt-6.1-sol、claude-sonnet-5-5 由 llm-pi-ai catalog.ts 补充，deepseek-flash 由 deepseek-v4-flash 派生。
- 绘图工具：`agents.py:2108` 原生模型仍固定为 gpt-image-2.6-flare（既有测试与产品决定），但原来只按该 id 精确查找，管理员以其他 id 注册时 Agent 绘图工具无法使用。现在原生 id 未授权（404）时，`:2111 _image_tool_alias` 在当前用户已授权目录中找 catalogModelId 为该原生 id 的托管别名（按 id 排序取第一个）。计费按供应商成本结算，模型 id 只作标签。是否让管理员另选绘图模型属于产品决定，本轮未改。

## 5. 重试不清空已有内容

`conversation-nodes/assistant.ts`：重试期间保留已显示的回答（retryPreview），新一次尝试出现可见内容后才替换。同步了上游 4955eaa680（visibleByIndex 缓存）与 19956a1da9（已显示的系统提示卡只隐藏不撤回），并把上游重试用例改为"在新尝试有可见内容前保留已显示回答"，与 0.9.0 行为一致。

## 6. 空闲断线重连

根因（`src/lib/components/chat/DshSurface.svelte`）：

- 同一聊天、同一 Session 的重连（重新获取 workspace、等待重绑 ACK）也进入 `transitioning`，iframe 被设为 invisible 并显示"正在加载对话"。
- 空闲断线后可重试的失败直接显示不透明错误面板，遮住仍可用的对话，而 `scheduleRecovery` 已经在后台重试。
- 首次加载前失败的重试走 `start(true)`，`{#key frameDocumentId}` 重建 iframe，丢掉草稿。

修复：

- `src/lib/utils/dshSurface.ts:673 dshSurfaceView` 一处决定遮罩：iframe 仍显示当前绑定聊天且 Session 未变时，重连期间保持可见、可输入，可重试错误不显示面板；只有切换聊天、切换 Session、首次加载或需要登录/刷新的错误才遮住。编辑替换仍可见但不可输入（沿用 workspaceRebinding）。
- `DshSurface.svelte:224` 使用该结果；`:643` 重试先走已有的 `recoverInitialDraft()`，失败才重建文档；`:987` 同聊天重连期间的 prompt-accepted 不再被丢弃，发送走正常路径并使用对话内已有的连接中状态。
- 没有新增重连横幅、状态条或发送队列；本轮也没有此前添加过的此类代码需要移除。`{#key frameDocumentId}` 保留，它只在强制新文档时生效，用来隔离旧文档的消息。

## 7. 协调者追加

- DSH 同步提案 ui-chat-conversation-nodes.patch、token-meter-summary-excluded.patch 已应用；summary-list.host.spec.ts 恢复 TokenMeter 挂载并把 contextPressure、contextBreakdown 加回 SUMMARY_EXCLUDED_KEYS。
- 4 个子智能体权限继承测试失败在干净 HEAD 已存在（临时工作树 /tmp/wl-head-check 复现）。3 个因为 `subagent/authorize` 以 `serial`（异步）派发，在捕获策略前插入了 await；改为同步 `bail`（index.ts:306/330/354/607，事件注释 `@mode bail`），唯一监听者 session-controller capabilities.ts:80 本就是同步的。第 4 个是 inheritance.spec.ts 的旧文案。
- host tsc：workflow-ptc/src/index.ts:200 TS2345、model-selection-settings.spec.ts:168 TS2322 已修复，`tsc -b tsconfig.host.json` 0 错误。

## 7.0 模型市场与删除过期模型

- 删除模型不删历史：`model` 表没有被任何表外键引用；chat、chat_message、agent_session、agent_run、agent_usage、credit_log 只以字符串保存模型 id。`Models.delete_model_by_id` 只删模型行与 access_grant。新测试 `test_model_delete_keeps_history.py` 在开启 SQLite 外键的情况下删除模型行，确认上述表逐行不变。
- 市场只来自当前用户已授权目录（`routers/models.py get_model_prices`），删除后目录缓存失效，不会残留；`test_model_market_removed.py` 覆盖排序表与价格表里仍有已删 id 的情况。
- 用量与账单：按模型拆分优先用当前名称，其次扣费时记录的名称，最后用 id（`subscription_usage.py:182`）；账单日志显示扣费时保存的 id/name。新增测试覆盖已删模型。
- 回退：新对话已按“保存的选择 → 管理员默认 → 第一个可用模型”解析；子智能体已删模型回退到第一条授权路由。新修：
  - `dsh_web.py _resolve_chat_context`：没有会话的旧对话若模型已删，原先 404 打不开；现在先用同一原生模型的其他别名，否则用下一个有效默认模型，对话历史不改。已有会话仍由 DSH 内模型选择处理，不静默换模型。
  - `routers/tasks.py:286` 标题生成把 DEFAULT_MODELS 按 `;` 拆分，实际是逗号分隔，默认模型从未生效；改为 `,`。
  - 管理员模型设置弹窗载入时去掉目录中已不存在的默认模型、默认置顶与标题模型 id，保存不会再写回（`retainCatalogModelIds`）。
- 价格表由另一任务维护，本轮未改。

## 7.1 svelte-check

基线 307 errors / 8 warnings / 86 files；现在 296 errors / 8 warnings / 79 files，只减少不增加。清除的是 ModelEditor.svelte（4，`preset`/`direct` 用局部类型，`hidden` 加入 ModelMeta）、ModelEditor.test.ts 与 subagentModel.test.ts（afterEach 返回值）、admin/Settings/Models.svelte 与 workspace/Models.svelte（async onMount 返回的清理函数会被 Svelte 忽略，键盘监听从不移除；改为同步注册监听、异步加载另行执行）、ModelList.svelte（元素类型）、PersonalModels.svelte（`hidden`）、model-connections.test.ts（`it.each` 会展开内层数组，原用例实际没有传入数组；Managed 的 meta 增加索引签名）。

## 验证

- 后端 24 个相关测试文件：718 passed。
- 前端 vitest：ModelEditor、subagentModel、dshSurface、model-connections、model-groups、wangh 共 101 passed。
- DSH：ui-chat、subagent、token-meter、resident-follow-readiness 共 88 files / 1630 passed。
- `tsc -b tsconfig.host.json`：本轮涉及的包 0 错误；最后一次运行出现 1 个与本轮无关的错误 `packages/boot/app-boot/src/profile.ts(370,29) TS2339 optionalDependencies`，来自另一任务未提交的 app-boot 修改（`DshPackageManifest` 尚未声明该字段），未改动。

## 运行时负责人

- 不需要新增或修改环境变量；现有 `WANGLAB_MODEL_REASONING_OVERRIDES` 已与目录核对一致。
- 镜像需包含 ensure-provider-config.py 修复，否则字典形式的连接配置每次启动仍会追加重复行。已有重复行需管理员在连接设置中删除一次（脚本不删除已有行）。
- 临时工作树 /tmp/wl-head-check 未能自动删除，请执行 `git worktree remove /tmp/wl-head-check`。
