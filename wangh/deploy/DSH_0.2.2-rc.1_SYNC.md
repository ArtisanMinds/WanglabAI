# DSH 0.2.2-rc.1 同步状态与后续更新手册

测量日期 2026-11-10。对象为 wangh/dsh 工作区，包含未提交的 web search/fetch、计费 toolUsage、subagent 路由等修改。参考仓库 subproject/deepseek-harness 只作只读比较输入，运行时与构建都不引用它。本文没有修改锁定、版本号、补丁或代码。

## 1. 基线与目标

| 项目 | 值 |
| --- | --- |
| 锁定基线（upstreams.json / dsh-source.json / patches/dsh.json） | `5badb15009ae1756c3afe0ae0cef1faafc290ccc`，tag `dsh-v0.2.1-alpha.1`，2026-10-03，patch_level `wanglab-1` |
| 参考目标 | `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`，tag `dsh-v0.2.2-rc.1`，2026-11-04 |
| 跨度 | 5112 个提交，其中 3734 个非 merge；应用 `exclude` 规则后变更 12203 个路径 |
| 包数 | 基线 319 个，目标 370 个，本地 319 个 |
| 本地版本字段 | 根 package.json、apps/cli/package.json（`version_file`）以及 324 个包的 package.json 均为 `0.2.1-alpha.1` |
| 依赖基线 | 本地 vendor/cordis 4.0.5-alpha.1（上游 4.1.0），cosmokit 1.8.6-alpha.1（1.9.0），schemastery 3.18.5-alpha.1（3.19.0），loader 1.0.6-alpha.1（1.1.0），hmr 1.0.20-alpha.1（1.1.0）；`@earendil-works/pi-ai` ^0.87.1（上游 ^1.3.0）；pnpm 11.7.0（11.28.5）；Node `^22.19 \|\| >=24`（上游 `>=24.9.0`，Dockerfile dsh-build 使用 node:22） |
| `check` 当前状态 | `dsh: ok; patch-source-mismatch`：wanglab-1 overlay 在 0.8.1 之后没有重新 record |

## 2. 结论

**不能如实声称“基于 DSH 0.2.2-rc.1”。** 本地仍是 0.2.1-alpha.1 树，只从 0.2.2-rc.1 挑选移植了核心修复。建议的对外表述是：

> DSH 0.2.1-alpha.1 + Wanglab overlay，已选择性回移 0.2.2-rc.1 的核心修复（截至 fcc0ad4621）

简写为 `0.2.1-alpha.1+wanglab (rc.1 backports)`。不要使用“0.2.2-rc.1 + wanglab overlay”，因为下表显示上游变更绝大部分并不在本地。

### 2.1 文件级测量（上游 5badb15..fcc0ad46 变更的每个路径，与 wangh/dsh 比较）

分类口径：
- “相同”：本地 blob 等于目标版本。
- “已回移”：上游新增行至少 90% 在本地出现，删除行在本地消失。
- “部分”：上述比例在 30% 到 90% 之间。
- “本地独立”：本地内容与基线、目标都不同，且上游增量基本没有进入本地。
- “保留”：上游删除了该文件，本地仍保留。
- “未回移”：本地等于基线。

| 范围 | 上游变更文件 | 相同 | 已回移 | 部分 | 本地独立 | 保留 | 未回移 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **代码与配置（主口径）** | 5608 | 27 | 18 | 50 | 297 | 8 | 5208 |
| 文档、测试、快照（附列） | 6595 | 42 | 25 | 77 | 433 | 4 | 6014 |

代码口径中，已吸收上游增量（相同 + 已回移 + 部分）的文件共 95 个，占 1.7%。5208 个未回移文件的分布如下：

- 1209 个属于本地完全没有的 68 个上游新包，其中 41 个是 experimental 包。
- 866 个属于本来不跟进的区域：apps/desktop*、apps/cli、apps/vscode、experimental、team、acp、sdk、python、.github、scripts、native、vendor、test-support、ptc-runtime。
- **3133 个属于本地已有并在使用的包**，这是真实差距。数量最多的是 ui-primitives 61、ui-chat 54、ui-settings-account 49、ui-schedule 47、ui-conversation 41、documentpreview 35、ui-tool 34、plugin-manager 33、ui-workspace 32、subagent 31。其中 383 个是 package.json，198 个是 tsconfig。

按区域统计的代码文件：

| 区域 | 上游变更 | 相同 | 已回移 | 部分 | 本地独立 | 未回移 |
| --- | --- | --- | --- | --- | --- | --- |
| core / session / agent | 301 | 3 | 5 | 5 | 11 | 277 |
| llm | 123 | 0 | 1 | 3 | 15 | 104 |
| api（session-controller、gateway、terminal 等） | 169 | 2 | 0 | 5 | 17 | 145 |
| compaction | 40 | 0 | 0 | 0 | 3 | 37 |
| subagent | 145 | 0 | 0 | 0 | 6 | 139 |
| web（search/fetch） | 75 | 0 | 0 | 1 | 8 | 66 |
| fs / shell / sandbox / subprocess | 230 | 0 | 1 | 3 | 8 | 218 |
| client UI | 1519 | 17 | 10 | 20 | 193 | 1279 |
| boot / bundle / preset | 201 | 1 | 0 | 1 | 9 | 190 |
| 其他 packages（含新包、experimental） | 2312 | 4 | 1 | 12 | 23 | 2272 |
| apps/web | 11 | 0 | 0 | 0 | 2 | 9 |
| apps/desktop*、cli、vscode | 220 | 0 | 0 | 0 | 3 | 217 |
| vendor | 28 | 0 | 0 | 0 | 1 | 27 |
| scripts、.github、native、python、根目录 | 234 | 0 | 0 | 0 | 6 | 228 |

文档、测试与快照的未回移明细：.agents/notes 794，docs 766，snapshots 1030，website/benchmarks/examples 42，tests/spec/e2e/fixtures 2478，README 与 i18n 904。

### 2.2 提交级测量

方法：对每个非 merge 提交，取其新增的非文档代码行（长度大于 12），检查是否出现在本地对应文件中。

| | 已在本地（≥80%） | 部分（30% 到 80%） | 不在本地 | 无代码 |
| --- | --- | --- | --- | --- |
| 全部 3734 提交 | 127 | 169 | 2094 | 1344 |
| 在用区域的 fix/perf 提交（840） | 88 | 77 | 675 | – |

### 2.3 整树距离

- 本地共 14411 个文件，其中 8629 个与 0.2.2-rc.1 相同，13057 个与基线相同。
- 相对基线，本地 overlay 修改 1362 个文件，其中代码 613 个。
- 用同步工具对 fcc0ad46 做离线 dry-run（命令见第 7 节），三方合并有 **495 个冲突文件**，其中 213 个是代码。冲突集中在 ui-chat 23、ui-primitives 20、ui-conversation 20、session-controller 15、ui-trajectory 8、ui-sidebar-right 8、ui-sidebar-files 7，另有 10 个 package.json。

## 3. 已从上游取得的内容（按包）

来源：audits/2026-10-15-upstream-stability-sync.md、2026-10-17-core-plugin-sync.md、2026-11-06-dsh-core-sync.md，并经本轮提交级扫描复核。“已在本地”指主要代码行已出现在本地。

| 包 | 上游提交 | 目的 |
| --- | --- | --- |
| session-projection、session-projection-cache | eb1713f856、33101ad29f、5224454492、746c2a4acd（部分）、b3b82021d5（部分）、a9bbe0c220、92f9e79fac、f230fc2fc2 | 注册句柄 `ProjectionRegistration`/`ProjectionHandle`；released unit 保留 checkpoint；`wire.summary` 与 `summaryKeys()`；注册错误改为 rejection |
| session-controller | 92f9e79fac、8e2dd67de8、6292808bf9（list 只取 summary key）、3be7d56c6d（重复 fork 标题）、8706daa679（输入接受后重试去重，手工适配） | 会话列表性能与稳定性 |
| session-stats、session-turn-outline、tool-todo | 92f9e79fac 系列 | `summary: false` 标记 |
| ui-conversation | d27dc27538（增量 flush 失败后重建窗口）、deebbf3191（粘贴路径整体 token）、06fa431947、a0d31a9f27、9bdd420512、92b23cb792 | 对话窗口健壮性与输入框 |
| ui-chat | 4955eaa680（流式时缓存 block 可见性）、19956a1da9（隐藏而非撤回 system prompt 卡片）、0d52c0d6a2 | 流式渲染性能 |
| ui-trajectory | 728bf7e71c、c099ecdfd5、86bf2734c6、bb2a0197d4、f56820cabf、37c2fa40ac | 轨迹视图正确性 |
| ui-dockkit | 7bfe4ad07f、38c1b9b835、85812a9777、22ea16f2e9、dcaaa11e5e、7623307aaf、0b8eabaf66、9c5958b07b、3d746bc794（新增 TabBody.tsx、spring.ts，与上游相同） | 浮动面板与 tab 行为 |
| ui-sidebar-right、documentpreview、ui-primitives | 3acbd08867、a55c9c5ddf、c72582e587、1598d8113b、dbc7ae17dd、a150f22c91、845c155faa、d1ad034443、82b43da3dc | 侧栏与预览细节、高亮 |
| compaction-basic | cf7229e72a | 摘要超限时缩小前缀重试（`allowSmallerPrefix`） |
| llm-pi-ai、llm-deepseek | 1abd104891、b46adf9f64（超出图片数量上限时卸载旧图）、624c3e91a9 | 请求边界 |
| agent-loop、agent-instructions | 2676c67f32、4263144de2、114da79e42 | prompt 前缀稳定；teardown；指令链预算 |
| session-persistence-jsonl、session-reference | 6aa157a05a（部分）、1103b0277b、768473d755 | 列表并发预算；迁移 verifier 退出；标签服务一次解析 |
| api/gateway、terminal-controller | 898ed6d192、e0b1ba7412、0ae278b935（新增 inventory.ts，与上游相同） | 心跳活跃判断；会话共享终端发现 |
| session-format-v0-to-v1 | e51cb3959f、dffda31215（部分） | subagent descriptor 迁移 |
| util/values、util/timeout | 3ccae5ad75、b53f21e80e、99670bab72 | JSON 遍历性能；deadline |
| skill-filesystem、tool-skill、fs/tool-fs-search、tool-bash-persistent | cb046fde2c、ef0e2b3461、c5db86f864、b1c8c9bbbc/f9ef03834a（部分）、080a2c60b3、967ba4c4b8 | 技能目录容错；glob 剪枝；关闭 bash 历史展开 |
| plan-mode、ui-goal、ui-user-questions、ui-deliverables、workspace、hmr、vendor/cordis | 18a4bc4093、83644b6b37、bf8d8494ba、1c34cd578b、7d14714601、14e9bf61cb、be7d58308c、288a2bd6dc | 小修 |

以下是 /tmp/dshsync/proposals 中尚未应用的提案。/tmp 中的文件可能丢失，需要时应重新生成：
- token-meter-summary-excluded.patch
- token-meter-33c37200f8.patch
- ui-chat-conversation-nodes.patch
- chat-ab627b91ce.patch
- core-0aed8de976.patch 等

## 4. Wanglab 有意保持的分歧

依据是 overlay 中的 613 个代码文件（`git diff` 与源码注释）。下次合并遇到冲突时，**以本地为准**，再按需吸收上游。

| 主题 | 位置 | 内容与理由 |
| --- | --- | --- |
| 嵌入宿主 | client/connection/src/client/embed.ts、browser-url.ts；ui-chat、ui-conversation、ui-settings、ui-theme、ui-sidebar-terminal 下的 `embedded-*` 文件；EmbeddedWorkspaceSeat.tsx | DSH 作为同源 iframe 嵌入 WebUI。宿主通过 `__DSH_*` 全局注入会话、模型身份、外观与偏好。新增 `dshEmbeddedWebFetchDefault` 用于读取模型级 Fetch 默认值（未提交） |
| 计费 | ui-chat/src/client/billing.ts、chat/TurnUsageMetric.tsx、StatsPills.tsx；ui-conversation/src/client/contract/billing.ts | 读取 New API 结算收据。按 turn 显示 token 分桶与金额，不做估算计费。新增 `toolUsage`（`deepseek-search`、`deepseek-fetch` 的成功次数与金额，未提交）。结算以 WebUI 为权威 |
| 模型目录 | ui-model-selection/src/client/{directory,catalog,service,slots,ModelSelect}.ts(x) | 共享目录状态加 `pinnedModels`、`modelOrder`、`retainedEffort`；通过 `updateDshEmbeddedModelMetadata` 与 WebUI 模型目录同步。WangH 模式下关闭 ui-settings-models |
| 服务端工具与能力 | session-controller/src/wangh-tools.ts、image-tool.ts（`generate_image`）、capabilities.ts、history-import.ts、assistant-text-edit.ts、agent-lifecycle.ts；保留上游已删除的 model-selection-projection.ts | executor 凭据只由服务端签发；会话持久化工具与技能选择；历史导入不重新计费；助手文本更正；空闲 Agent 回收。capabilities.ts 未提交改动：`web_fetch` 从 CORE 移到 WORK，增加 `webToolOverrides.fetch` 与模型级 `webToolDefaults` |
| 搜索与抓取 | web-search-deepseek/src/hosted-provider.ts（按路由使用各模型原生 hosted search）、hosted-tools.ts（新文件，未提交）；tool-web 的 search.ts、fetch.ts、index.ts；web/src/types.ts；web-fetch-http/src/fake-ip-resolver.ts；保留 web-search-exa、web-search-perplexity | hosted-tools.ts 经 WangH gateway 直接执行 Search/Fetch，使用签名 run credential 中的 `web_tools` 能力，不使用模型凭据，也不做辅助生成。新增 `toolsCount`、`toolsMaxResponseBytes`、`toolsMaxBodyChars`、`toolsSendOriginalQuestion`，以及 `model-hosted` fetch provider。tool-web 新增 `searchSummaryMaxChars`（800）与 `searchMaxOutputChars`（20000）。结果字段增加 `summary`、`rerankScore`、`authority`。web_fetch **保留公网地址校验与地址钉定**，只把 198.18.0.0/15 的 Fake-IP 应答交给运营方配置的 DoH 重新解析。不采用上游 2f01ad549c（允许访问非公网地址），因为多租户环境需要防 SSRF。不采用上游 web-deepseek-api 包 |
| subagent 模型路由 | tool-subagent/src/index.ts（`registerModelDiscovery`，默认 true）、model-selection-settings.ts；bundle/web-app/presets/standard.patch.yml 中 fork 设 `registerModelDiscovery: false`；.agents/notes/…/2026-08-24-user-authorized-subagent-model-routes.* | 由用户授权精确路由表；多个委派工具共用一个 `list_subagent_models`。WebUI 侧对应 test_subagent_model_preference.py |
| 侧栏文件 | ui-sidebar-files/src/client/ 下约 20 个新增文件（workspace-ops、workspace-batch、TrashConfirmation、FileComparisonPanel、file-changes*、useUploadQueue、UploadProgressList、reference.ts、file-tree-sort 等） | 文件夹作用域、批量操作、回收站、变更对比、上传队列、@ 引用插入。对接 WangH 执行器网关 |
| Markdown、复制、预览 | ui-primitives/src/markdown/{latex-*,copy-*,table-export,document-preview*,CodePreview,TableBlock}.ts(x)、clipboard-html.ts、file-icons.ts、upload-*.ts；documentpreview 的 video/、html/LazyHtmlBody.tsx | Word/PPT 公式与表格复制、编号公式、视频预览、文档预览 worker |
| LLM 运行时 | llm-pi-ai/src/native-compaction.ts（OpenAI Responses 服务端压缩）、context-budget.ts、native-context-tokens.ts、replay.ts（Gemini thoughtSignature）；patches/@earendil-works__pi-ai@0.87.1.patch | 原生压缩与输出预算；固定 pi-ai 0.87.1 并打本地补丁 |
| 压缩、检索、格式 | compaction-basic/src/file-operations.ts；session-query-sqlite 的 worker、database、fts-text；session-format-v1..v4 迁移（继承 inbox 对账）；util/values 的 model-failure* | 文件操作 checkpoint；搜索库放到 Worker；旧会话迁移；安全的失败投影 |
| 部署组合 | wangh/runtime/wanglab.patch.yml（不在 wangh/dsh 内） | 关闭 client-hmr、ui-settings-models、plugin-inventory、ui-settings-account、ui-schedule、ui-open-in-app、session-title-llm、session-reference、fs-sandbox、subprocess-local、attachment-local 等；注入 /opt/wangh/*.mjs 执行器、网关与附件实现 |
| 品牌 | app-boot、web-app 文案 | WangH 文案。web-app.spec.ts 中 “DeepSeek Harness implementation checkout” 断言因此失败，属已知差异 |

## 5. 有意不采用

| 内容 | 理由 |
| --- | --- |
| 68 个上游新包中的 41 个 experimental 包（liveshare、cua、forge、translator、各类 recommendations、action-cards、webhook、worktree、ralph 与 session-titles bundle 等） | 没有挂载路径，产品不需要 |
| boot/plugin-market、client/ui-plugin-market、util/plugin-market-index、plugin-detail、official-bundles | 使用自有技能市场（见 memory 中的 feedback-upstream-port-by-need） |
| team/agent-team、ui-agent-team、api/remote-access、message-quotes、ui-context-menu、ui-file-drag/file-actions、ui-entry-customization、ui-secret-mask | 新产品面；WangH 嵌入模式下没有入口 |
| core/tool-executor-ptc、tool-executor-native、fs/fs-patch、session/working-directory | 跨包重构；本地使用 /opt/wangh 执行器 |
| apps/desktop*、apps/cli、apps/vscode、acp、sdk、python、native、.github、发布脚本 | 不在 Web 部署路径上 |
| 上游搬迁或删除的 17 个本地包（hooks/*、webhook/*、terminal/tool-terminal、workflow/tool-ralph、session-query/tool-session-query、skill/skill-badge、experimental/agent-team*、subagent/subagent-in-process-driver、web-search-exa/perplexity、session-title-all-prompts-llm） | 预设仍按旧路径引用，例如 tool-ralph 在 standard、ptc、cordis 三个 preset 中。迁移需要同步修改 preset |
| ff731c72de、c3efd4bff8、e152f17bb2、33c37200f8（删除 StateMap，token-meter 改读 retained state） | 本地约 40 处仍按 key 读取 |
| 2f01ad549c（web_fetch 访问非公网）、40b75d7ef8、a37a5ca395（上游的 Fake-IP 方案） | 本地有更严格的等价实现，见第 4 节 |
| e5b68798b9、d3972b1af5 | 本地 Agent 在 setup 完成后才发布，不存在该竞态 |
| a1659120a3、04f1a699ee | 本地设计不同，或只是 lint 层面的改动 |

## 6. 待回移差距（按优先级）

状态取自提交级扫描，“x/y”表示本地已有的上游新增行数与总新增行数。

**P1：正确性，影响 WangH 实际路径**

| 提交 | 包 | 内容 | 状态 |
| --- | --- | --- | --- |
| 1f3bc8b22b、f8217a4fe1、be6ed7f0aa、5a17181af2 | llm/llm content.ts | 工具增删后重建请求历史基线；不复制未变化的历史 | 不在本地 |
| 84a6d2bcaf | llm-pi-ai adapter | 保留后续 system reminder | 2/24 |
| 156dad153d、d54475a681 | llm-deepseek、llm | 全部工具延迟时使用占位锚点；保留 header override 与安全诊断 | 不在本地 |
| 321d6362c5、aa68564ff4 | compaction-basic | 切换模型前先压缩历史 | 13/49 |
| a472820428 | session-controller、agent | 销毁时等待投递完成；图片 prompt 保序 | 7/80 |
| 47b6867566、cc0e980e48、49a7a75d75 | core/tools、session | 已接受调用取消后的结算；store 写入与生命周期通知对齐 | 不在本地 |
| 317e56d108、38e5684d5c | session-controller、ui-conversation | Inbox 行先于收据到达；continuation 资格判定 | 不在本地 |
| 7609189262、41ea4eb6de、5a75c8b4a5、feff25e8f7、76a36fee3b | subagent | 发现结果与授权目录取交集；按路由报告错误；reasoning 覆盖需要显式路由；先初始化模型选择；只等待调用方 inbox。与本地 subagent 路由分歧直接相关，需要合并而非覆盖 | 不在本地 |
| f673eec903、0d7ae41c8f | web-fetch-http policy | 畸形 charset 解码 | 部分 |
| e8bdbbe823、ef284800b9 | tool-fs-search glob | 前缀路径语义 | 不在本地 |
| cc79cf553b | llm-retry | 激活期间保留恢复请求 | 不在本地 |

**P2：性能、内存、体验**

| 提交 | 内容 | 前提或状态 |
| --- | --- | --- |
| af4ae072ce、e1e3f3a2c2 | 每个会话限制保留的实时工具结果 | 长会话内存 |
| 945006c984 | 每个事件只发一个 projection frame，77/117 | 需要 history controller |
| e8488f6b41 | 退出码展示 | – |
| b4c2706c41 | 切换会话时保留文件树视图，24/55 | 与本地 ui-sidebar-files 冲突 |
| ae07093132、a4426261ab | 回合结束与 steer 时 transcript 保持稳定 | 跨 ui-chat 的大改动 |
| 2c990f0b14、0cb15241c0、0e8bfc1b9d、5f01833f80 | CSS anchor 浮层 | – |
| 9005026ea6、e5269b3bd6 | plugin-manager 诊断 | 低优先：插件安装已关闭 |
| e8e43fc4c0 | Gemini Chat Completions thought signature | 依赖 pi-ai 1.3.0 补丁。本地 replay.ts 已有 thoughtSignature 处理，需要核对是否等价 |

**P3：基础设施，须成组升级，单独立项**

- vendor cordis 4.1.0 一族（release 60d811de43）
- pi-ai 1.3.0：需要重写本地 0.87.1 补丁
- Node 24：上游 upgrade-guide v0.2.1-rc.2/node-24；Dockerfile 的 dsh-build 阶段使用 node:22
- pnpm 11.28.5 及 pnpm-lock 重生成

这些完成之前，大量上游 package.json 与 tsconfig 变更（581 个文件）无法直接取用。

**必读的上游升级指南**：docs/upgrade-guide/ 下 0.2.1-alpha.1 到 0.2.2-alpha.3 共 116 篇。与本地关系最大的是：
- session-projection-handles
- projection-released-checkpoint
- projection-snapshot-scope
- projection-event-frames
- web-fetch-private-destinations
- web-search-default-provider
- web-search-credential-modes
- subagent-explicit-reasoning
- subagent-names
- model-switch-compaction
- session-model-selection
- pi-ai-request-image-count
- session-store-writes
- node-24

## 7. 下次更新的流程

前提：所有并行修改已合入并提交，`git status wangh/dsh` 干净。

```bash
cd /home/wanglab/member/WanglabAI
S=subproject/deepseek-harness
NEW=<新上游提交>   # 例如 rc.2 的 tag 提交

# 0. 同步工具的离线缓存需要包含目标提交（可从 subproject 本地取，不必联网）
git --git-dir ~/.cache/wanglabai-upstreams/dsh fetch "$PWD/$S" "$NEW"

# 1. 先把当前 overlay 固化到现锁定基线，使 check 与 verify 恢复绿色
python3 wangh/deploy/sync-wangh-upstreams.py record --source dsh --offline --yes
python3 wangh/deploy/sync-wangh-upstreams.py check --source dsh
python3 wangh/deploy/sync-wangh-upstreams.py verify --source dsh --offline

# 2. 列出上游增量，按包和提交挑选（参照本文第 6 节）
git -C $S log --no-merges --oneline <上次参考提交>..$NEW -- packages/<pkg>
git -C $S diff --stat <上次参考提交> $NEW -- packages/<pkg>

# 3. 逐文件三方合并：base = 上游父提交（或锁定基线），theirs = 上游，ours = 本地
git -C $S show <base>:<path>  > /tmp/m/base
git -C $S show $NEW:<path>    > /tmp/m/theirs
git merge-file -p wangh/dsh/<path> /tmp/m/base /tmp/m/theirs > /tmp/m/out   # 审阅后再写回
#    整包或整提交无法套用时跳过，并记入审计

# 4. 用 dry-run 预览差距；冲突列表就是真实分歧面，dry-run 不会修改源码
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh --offline --ref $NEW
```

`update` 会因第 4 节的有意分歧产生冲突，永远无法收敛。不要用 `update` 落地；采用上面的手工三方合并，再用 `record` 记录。

验证（在 `cd wangh/dsh` 下运行）：
- 受影响包的定向测试：`npx vitest run packages/<area>/<pkg>`
- 类型检查：`npx tsc -b tsconfig.client.json` 必须 0 错误；`node --max-old-space-size=4096 node_modules/typescript/bin/tsc -b tsconfig.host.json`
- 改过 README 或 docs 后运行 `pnpm run verify-translation-pairing`
- 涉及会话格式时运行 `npx vitest run --config vitest.e2e.config.ts <spec>`

仓库根目录下的验证：
- 后端单测：backend/open_webui/test/unit/test_dsh_*.py、test_harness_*.py、test_wangh_search_composition.py、test_subagent_model_preference.py、test_new_api_billing.py、test_billing_lifecycle.py。可按 REGRESSION_REPAIR_CHECKLIST.md 的隔离容器方式运行。
- 运行时：`pytest wangh/runtime/tests`，以及 `node --test wangh/runtime/tests/*.test.mjs`（需要已构建的 node_modules）。
- 同步工具：`pytest wangh/deploy/test_sync_wangh_upstreams.py`。

收尾：
1. 重新运行 `record --source dsh --offline --yes`、`check`、`verify --offline`。
2. 在 wangh/deploy/audits/ 新增一份审计。
3. 更新本文第 2、3、6 节的数字与清单。

### 7.1 测量方法（复现第 2 节）

1. 对 `git ls-tree -r 5badb15` 与 `git ls-tree -r <NEW>`，按 upstreams.json 的 `exclude` 过滤后取 blob 差异，得到上游变更集合。
2. 对本地文件运行 `git hash-object --no-filters`，分别与基线、目标 blob 比较。
3. 与两者都不同的文件，按“上游新增行在本地出现的比例”归入已回移、部分或本地独立。
4. 文档与测试的判定：路径匹配 `^(\.agents|docs|snapshots|website|benchmarks|examples)/`、`/tests?/`、`.spec.`、`.e2e.`、`/fixtures/`、`README`、`.i18n.yaml`、`.md`。

## 8. 正式把锁定提升为 0.2.2-rc.1 的步骤与风险

工具没有“只改基线”的命令。`record` 只接受当前锁定的提交，`update` 会因 495 个冲突失败。如果确实要提升，步骤如下（每一步都需要用户授权）：

1. 修改 upstreams.json 的 `sources.dsh.commit` 为 fcc0ad4621…0159，`version` 为 `0.2.2-rc.1`。
2. 修改 wangh/runtime/dsh-source.json 的 commit 与 version。
3. 修改 wangh/dsh/apps/cli/package.json 的 version（`check` 读取 `version_file`）。根 package.json 与各包版本是否同步另行决定。
4. 确保缓存中有 fcc0ad46（第 7 节第 0 步），然后运行 `record --source dsh --offline --yes`、`check --source dsh`、`verify --source dsh --offline`。

风险：
- **语义失真**：新 dsh.patch 等于“fcc0ad46 → 本地树”的差异，实质是把上游约 1.2 万个文件的变更反向撤销，包括删除 6733 个上游新增文件。补丁体量约等于上游 diff（约 98 MB），而当前为 4.9 MB。锁定看起来是 rc.1，代码其实是 alpha.1 加回移。
- **后续合并失真**：以 fcc0ad46 为 base 合并 rc.2 时，凡是 rc.1 改过而本地未取、rc.2 又没有再改的文件，会静默保持旧版本；rc.2 再改的则冲突。上游新包会被视为本地删除。差距因此从“可审计的未回移”变成“被记录为 Wanglab 有意删除”。
- **构建标识**：Dockerfile 以 upstreams.json 的 commit 作为 `DSH_CLIENT_COMMIT_HASH` 写入侧栏，提升后 UI 会显示 rc.1 提交。

建议：在第 6 节 P1 完成、P3 依赖升级完成、dry-run 冲突降到只剩第 4 节分歧之前，保持 5badb15 锁定，只运行第 7 节第 1 步的 `record` 修复 `patch-source-mismatch`。对外使用第 2 节的表述。
