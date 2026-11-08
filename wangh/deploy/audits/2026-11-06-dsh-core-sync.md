# 2026-11-06 DSH 核心同步审计

本轮将 wangh/dsh 的 DSH 核心按提交选择性回移到参考上游 deepseek-harness fcc0ad4621（0.2.2-rc.1）。参考仓库只读，没有整体覆盖任何包，没有修改 VERSION_NOTES.md，没有构建镜像、部署或调用付费模型。

## 基线与锁定状态

| 项目 | 值 |
| --- | --- |
| 参考上游 | subproject/deepseek-harness fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159 / 0.2.2-rc.1 |
| 本地锁定 | wangh/deploy/upstreams.json 与 wangh/runtime/dsh-source.json 仍为 5badb15009ae1756c3afe0ae0cef1faafc290ccc / 0.2.1-alpha.1，patch=wanglab-1 |
| 差距 | 5badb150..fcc0ad46 共 5112 个提交、12123 个变更文件；vendor/cordis 版本不同（本地 4.0.5-alpha.1，上游 4.1.0）；本地缺少 plugin-market、dsh-tool-testkit、history controller 等包 |

结论：完整锁定升级不可行。本轮不改 upstreams.json 的 dsh 条目、dsh-source.json 和 wangh/deploy/patches/dsh.*，锁定继续如实指向 5badb150，回移内容由本审计逐项记录。

`python3 wangh/deploy/sync-wangh-upstreams.py check --source dsh --offline` 本轮开始前与结束后都报告 `patch-source-mismatch`；`verify --offline` 报告 `dsh: overlay replay fingerprint differs from destination`。开始前的不一致来自其他并行任务尚未提交的修改，因此本轮没有运行 `record`：此时记录会把其他任务未完成的修改一起固化进 wanglab-1 补丁。待所有并行修改合入后，应统一运行一次 `record --source dsh --offline --yes`、`check`、`verify --offline`。

## 已回移内容

方法：逐文件三方合并（base 为上游提交的父提交或 5badb150，theirs 为上游，ours 为当前本地文件），冲突手工解决；不能套用的提交整体跳过。

### session-projection：注册句柄与 released checkpoint（优先级 1）

来源：fcc0ad46 的 packages/session/session-projection/src/index.ts 与 src/types.ts，包含 eb1713f856（keep released units in checkpoints）、92f9e79fac / 6292808bf9 的 summary key 集合及注册句柄系列。session-projection-cache 由 5badb150→fcc0ad46 三方干净合并。

| 行为 | 说明 |
| --- | --- |
| 注册返回值 | `register(definition)` 返回 `ProjectionRegistration<S>`，类型为 `Promise<ProjectionHandle<S>> & (() => Promise<void>)`。定义同步安装；`await` 得到 handle；直接调用返回值释放注册（旧写法，标为弃用）。运行时是可调用 thenable，`typeof` 为 `"function"`，`instanceof Promise` 为 false |
| ProjectionHandle | `stateOf(session)`、`readerFor(session)`、`dispose(): Promise<void>`。注册释放后 handle 仍可读，按需用原 unit 折叠新事件 |
| 注册错误 | stateVersion 非法、同 key 不同 stateVersion、同 key 不同 `wire.summary` 均以拒绝返回值报告，不再同步抛出。当前宏任务结束前无人观察的拒绝由 `ctx.logger.error` 记录，插件保持激活 |
| released checkpoint | 最后一个注册释放后（refs===0），unit 退出事件驱动、snapshot、cachedSnapshot、restore、restoreFloor、viewCheckpoint、hydrate、materializeCells 与 session/created；`checkpoint(session)` 仍输出该 Session 的最后 cell，直到同 key 再注册并重新折叠日志 |
| summary key | `wire.summary?: boolean`（默认 true）、类型标记 `SessionProjectionSummaryExcluded<T>`、`summaryKeys()`；`snapshot`、`cachedSnapshot`、`viewCheckpoint` 与 `sessionProjectionCache.cachedSnapshot(header, keys)` 接受数组或 Set（`ProjectionKeySelection`） |
| 性能 | `snapshot(session, keys)` 只计算选中的 unit；`onEventChanged(listener)` 每个改变客户端视图的已提交事件只调用一次 |

与上游的有意差异：

- 保留 `SessionProjectionStateMap`（标为弃用）和带类型的 `stateOf(session, key)` 重载。上游 ff731c72de 删除了该表，但本地约 40 处仍按 key 读取（如 permission-presets、token-meter），本轮不迁移。
- 按 key 的 `stateOf` 不输出上游的弃用 warn，避免每次启动产生大量日志。compatibility.spec.ts 中两个用例与 loader-compatibility.e2e.ts 相应改为断言无 warn。
- 未迁移 AgentRegistry 回合状态所有权（`ctx.agents.turnBoundaryOf`）和 `installModelSelectionProjection` 的移除（c3efd4bff8 等）；它们是跨包重构。
- package.json 未增加 e2e 所需 devDependencies：Dockerfile 使用 `pnpm install --frozen-lockfile`，修改依赖会破坏锁文件。e2e 通过 tsconfig paths 解析。

README.md / README.zh.md 采用 fcc0ad46 文本并按上述差异改写兼容段落，删除本地不存在的 v0.2.1-rc.2 升级指南链接，已标记 key 列表改为本地实际的四个；README.i18n.yaml 已用 `verify-translation-pairing --write` 重新记录并通过检查。

### summary key 消费方（92f9e79fac、8e2dd67de8、6292808bf9）

- session-controller：list.ts 冷热两条路径都传入 `summaryKeys()`；`imageLimits` 声明 `summary: false` 并在 types.ts 标为 `SessionProjectionSummaryExcluded<ImageAttachmentLimits>`；`SessionProjectionHints.values` 为 `Partial<SessionProjectionSummaryValues>`；client 的 lineage.ts、service.ts、manager.ts 使用 summary/view 值类型。manager.ts 手工合并，保留本地 `'idle' | 'loading' | 'ready' | 'error'` 状态联合（本地没有 migration-required）。
- session-stats、session-turn-outline、tool-todo：wire 声明 `summary: false`，types.ts 加 SummaryExcluded 标记。
- 测试：新增 summary-list.host.spec.ts（去掉 TokenMeter 挂载与 contextPressure/contextBreakdown 两个 key，适配本地同步 `remote(ctx)`）与 summary-types.client.spec.ts（与上游相同）；session-projections.host.spec.ts 手工补入 6292808bf9 的断言：冷路径传入的正是 `summaryKeys()` 返回的同一个 Set。
- cordis-client-runner 的 api-catalog.ts 三方干净合并。tool-cordis 的 api-catalog.ts 是生成物，本轮未重新生成。

### session-controller 修复（优先级 2）

| 上游提交 | 本地修改 |
| --- | --- |
| 3be7d56c6d：重复 fork 使用不同标题 | client/contract/sessions.ts、client/sessions/service.ts（`increasedForkTitle(title, taken)` 跳过已占用标题）及 sessions-service.client.spec.ts 三方合并 |
| 8706daa679：输入被接受后重试 prompt 去重 | commands.ts 手工适配：`hasPromptRequest` 改为类方法，先查内存 inbox，再用 `WeakMap<Session, {offset, messages, requests}>` 从上次偏移增量扫描 `agent/inbox/spliced` 与 `user/message`，跳过 `seq < inheritedEventCount` 的继承事件；准备失败的 catch 分支再查一次，已接受则返回 `{ accepted: true }`。commands-upload-file.host.spec.ts 增加继承接受不复用、删除插入后恢复接受、并发准备失败仍确认三项；去掉修复时其中 2 项失败，加回后 27/27 通过 |

### ui-conversation：增量 flush 失败后重建窗口（d27dc27538）

assembler.ts、assembly.ts 与 conversation-registry.client.spec.ts 三方合并。增量更新抛错时，assembler 回放完整已加载窗口并以 `ConversationUpdateError`（`.rebuilt`、`.cause`）报告；重建也失败时保留原始错误且不发布。conversation-assembler.client.spec.ts 手工解决：保留新标题和重建失败用例，删除依赖本地不存在的 exclusive matches 功能的 describe 块。README 已补入“出错的 Definition 让每次发布都完整回放”限制；docs/subsystems/conversation.zh.md 补上 README 链接所需的 `window-update-paths` 锚点并重新记录 conversation.i18n.yaml。

该测试通过模块扩充加入 `recovery-probe` target，导致 ui-trajectory/tests/views.client.spec.tsx 的穷举 target 表在客户端类型检查中报 TS2741；按上游同一处写法改为 `Partial<ConversationTargetSources>` 并在缺失 target 时抛错。

### compaction-basic：摘要超限时缩小前缀重试（cf7229e72a）

region.ts 三方合并：`allowSmallerPrefix`、收到 LlmError `CONTEXT_WINDOW_EXCEEDED` 时用 `smallerBalancedPrefix` 将所选完整历史单元折半重试，单个单元仍超限才失败。index.ts 手工适配：新增 `compactAutomaticRegion(start, end, agent, signal?)`，以 `{ owner: 'current-turn', stability: 'whole-surface', allowSmallerPrefix: true }` 调用并清除 pressureObservations，用于上下文超限路径与压力重试循环；`/compact` 选区同样允许缩小；显式 `compactRegion(start, end)` 保持精确选区并向调用方报告超限。`pressureConfirmations` 默认值仍为 3。新增 summary-overflow.spec.ts；上游 summary-overflow-loop.spec.ts 依赖本地缺失的 `@deepseek-ai/dsh-tool-testkit`，未引入。README 已补入对应段落并重新记录 i18n。

## 未回移内容

| 上游提交 | 原因 |
| --- | --- |
| 945006c984：每个已提交事件只发一个 projection frame | 依赖本地缺失的 history/controller.ts、listener.ts 与 liveshare |
| a1659120a3：取消 Inbox 行时撤回排队回显 | 本地已跳过排队位置显示，设计不同；且涉及 ui-chat 由其他任务负责的部分 |
| e5b68798b9 / d3972b1af5：等待正在初始化的本地 Agent | 本地 agent-loop 在 setup 完成后才发布 Session，不存在该竞态；上游 agent-initialization.host.spec.ts 在本地 13 至 14 项失败，已删除未引入 |
| 04f1a699ee：continuation admission 返回同步 Promise | 只为 lint 调整 `runMaintenance` 回调形态，与本地 commands.ts 结构冲突，无行为收益 |
| ae07093132、0cb15241c0、5f01833f80、0e8bfc1b9d | 跨 ui-chat、ui-primitives、apps/web 的大范围 UI 改动，19 至 37 个文件冲突或本地缺失，且部分文件由其他任务负责 |
| 51856c3f4f：plugin-market SSH 重试 | 本地没有 packages/boot/plugin-market |
| 9005026ea6 / e5269b3bd6：插件安装与检查诊断 | 本地 plugin-manager 存在，但 index.ts、github-connection.ts、types.ts 等 4 至 9 个文件冲突；Web 预设中 tool-plugin-manager 为 `disabled: true`，wanglab.patch.yml 关闭 ui-settings-plugin-inventory，用户无法从 WangH 安装插件，收益低于冲突风险 |
| ff731c72de、c3efd4bff8、e152f17bb2、33c37200f8 | 删除 StateMap 与 token-meter 改读 retained state 的跨包重构，与保留按 key 读取的决定冲突 |

## 其他任务负责文件的合并提案

以下文件不属于本轮可编辑范围，本轮未修改，只生成提案：

- /tmp/dshsync/proposals/token-meter-summary-excluded.patch：packages/llm/token-meter/src/projection.ts 为 contextPressure、contextBreakdown 加 `SessionProjectionSummaryExcluded<…>`，usage-projection.ts 与 breakdown-projection.ts 的 wire 加 `summary: false`，与上游 fcc0ad46 一致。已用 `patch --dry-run` 确认可应用；应用后应在 summary-list.host.spec.ts 的 `SUMMARY_EXCLUDED_KEYS` 加回两个 key，并恢复 TokenMeter 挂载。未运行应用后的测试。
- /tmp/dshsync/proposals/ui-chat-conversation-nodes.patch：4955eaa680（assistant.ts 缓存每个 block 的可见性，流式时不再每次重算）与 19956a1da9（request-prompt.ts 隐藏已显示的系统提示卡片而非撤回）各自对当前本地文件三方干净合并的 diff，含对应 conversation-node-definitions.client.spec.ts 用例。两个提交改同一个测试文件，需按顺序应用。ab627b91ce 在其后有冲突，未包含。

## 验证

均为本轮在最终工作区上运行的结果（`cd wangh/dsh`）：

| 命令 / 范围 | 结果 |
| --- | --- |
| `npx vitest run packages/session/session-projection/` | 4 files，81 passed |
| `npx vitest run packages/session/session-projection-cache` | 2 files，48 passed |
| `npx vitest run --config vitest.e2e.config.ts …/loader-compatibility.e2e.ts` | 1 passed |
| `npx vitest run packages/api/session-controller` | 48 files，948 passed |
| session-stats / session-turn-outline / tool-todo | 18 / 18 / 33 passed |
| `npx vitest run packages/client/ui-conversation` | 46 files，724 passed |
| `npx vitest run packages/client/ui-trajectory` | 13 files，196 passed |
| `npx vitest run packages/compaction/compaction-basic` | 5 files，180 passed |
| `npx vitest run packages/extensions/cordis-client-runner` | 7 files，117 passed |
| `npx vitest run packages/bundle/web-app` | 9 files，45 passed，1 failed（见下） |
| 合并运行 session-controller、packages/session*、todo、ui-conversation、ui-trajectory、ui-chat、compaction、cordis-client-runner、token-meter、web-app | 306 files，5954 passed，2 failed，1 skipped |
| projection 消费方：time-context、agent、agent-loop、agent-team、goal、user-approval、user-questions、plan-mode、session-title、subagent、tool-cordis | 100 files，1849 passed，4 failed（见下） |
| `npx tsc -b tsconfig.client.json` | 0 错误 |
| `npx tsc -b tsconfig.host.json` | 2 个错误，均不在本轮文件中（见下） |
| registration.type-test.ts 单独编译 | session-projection 0 错误；另有 70 个 vendor/cordis、cosmokit、schemastery 错误，来自脱离各自 tsconfig 的严格编译 |
| `pnpm run verify-translation-pairing` | session-projection、compaction-basic、ui-conversation README 与 docs/subsystems/conversation.md 均一致 |

失败项与本轮无关：

- web-app.spec.ts “mounts dist serving…”：期望 “DeepSeek Harness implementation checkout”，实际为 app-boot 中已提交的 WangH 文案（522ba375b）。
- session-log-export archive.host.spec.ts：Config 多出已提交的 `registerCommand: true`，该包无本地修改。
- subagent continuation-inheritance.spec.ts 3 项与 subagent-in-process-driver inheritance.spec.ts 1 项：权限预设继承断言。临时 vitest 配置把本轮所有运行时源文件替换为 HEAD 版本后，这 4 项仍失败，因此与本轮无关；subagent 包正有其他任务的未提交修改。
- tsc host：workflow-ptc/src/index.ts(200) TS2345（其他任务的未提交修改）与 tool-subagent/tests/model-selection-settings.spec.ts(168) TS2322（本轮之前已存在）。

## 修改的文件

均在 wangh/dsh 下，另加本审计文件：

- packages/session/session-projection：src/index.ts、src/types.ts、README.md、README.zh.md、README.i18n.yaml、tests/registry.spec.ts；新增 tests/compatibility.spec.ts、registration-reader.spec.ts、summary.spec.ts、registration.type-test.ts、loader-compatibility.e2e.ts、fixtures/{cordis.yml, driver.ts, legacy-plugin.ts}
- packages/session/session-projection-cache：src/index.ts、tests/cache.spec.ts、tests/fixtures.spec.ts
- packages/api/session-controller：src/commands.ts、src/list.ts、src/types.ts（只改 summary 相关行，保留其他任务的 subagentModels 修改）、src/client/contract/sessions.ts、src/client/sessions/{lineage,manager,service}.ts；tests/{commands-upload-file.host, list-scheduling.host, manager.client, session-cold.host, session-projections.host, sessions-service.client}.spec.ts；新增 tests/summary-list.host.spec.ts、summary-types.client.spec.ts
- packages/session/session-stats、packages/session/session-turn-outline、packages/todo/tool-todo：src/projection.ts 或 src/index.ts，以及 src/types.ts
- packages/client/ui-conversation：src/client/conversation/{assembler,assembly}.ts、tests/conversation-{assembler,registry}.client.spec.ts、README.md、README.zh.md、README.i18n.yaml
- packages/client/ui-trajectory/tests/views.client.spec.tsx
- packages/compaction/compaction-basic：src/index.ts、src/region.ts、tests/compaction-basic.spec.ts、README.md、README.zh.md、README.i18n.yaml；新增 tests/summary-overflow.spec.ts
- packages/extensions/cordis-client-runner/src/client/api-catalog.ts
- docs/subsystems/conversation.zh.md、docs/subsystems/conversation.i18n.yaml

session-controller 的 agent.ts、capabilities.ts、image-tool.host.spec.ts 以及 web-app presets 的修改属于其他任务，本轮未改动。

## 风险

- 构建：没有新增依赖，pnpm-lock 与 package.json 未变。`register()` 的返回类型变化对未 `await` 的现有调用方保持兼容（可调用 thenable），客户端类型检查为 0 错误；host 类型检查剩余的 2 个错误不在本轮文件中，但若构建流程把 host 类型检查设为门禁，仍会失败。
- 注册错误从同步抛出改为拒绝。依赖 `try { register(...) } catch` 的旧插件不再在同步 catch 中看到错误，只会在日志中看到 `ctx.logger.error`。本地源码中没有这种写法。
- released checkpoint 会在插件卸载后保留 definition 闭包，直到同 key 再注册；正常运行不卸载插件，影响仅限热重载或开发环境。
- tool-cordis 生成的 api-catalog.ts 未重新生成，其中的 sessionProjections 描述仍是旧版本，只影响 cordis 工具给模型看的 API 说明。
- 锁定未升级且未运行 `record`，`check` 继续报告 patch-source-mismatch，直到其他并行修改合入后统一记录。
