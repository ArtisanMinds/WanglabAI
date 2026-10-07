# 2026-10-07 上游复用与本地差异完整度审计

范围：现有本地仓库、锁定上游提交、持久化补丁及实际源码。统计快照在本次孤立代码删除前采集；其他修复代理仍在编辑，以下不是最终发布指纹。没有下载仓库、修改版本说明、调用付费模型或操作生产。

## 比较基线与方法

| 来源 | 本地比较基线 | 结论 |
| --- | --- | --- |
| DSH | `subproject/deepseek-harness` / `5badb15009ae1756c3afe0ae0cef1faafc290ccc` | 与 `wangh/deploy/upstreams.json`、DSH 补丁清单锁定值一致 |
| Open Terminal | `subproject/open-terminal` / `b58442aa8599755525878f917b621e0145b0e8f7` | 与锁定值一致 |
| Terminal 管理器 | `subproject/terminals` / `80c6cc8958439c0b10f260b83527e29e8a51d916` | 按现有锁定提交比较 |
| Open WebUI | `subproject/open-webui` / `8bd8b4fac5e059578ac0c74b3c18d11139f88b7d` | 本地 main 上的 dev 合并提交；本地没有独立 dev 引用，不宣称已核对网络最新 dev |
| Pi | `subproject/pi` / `2989eb581f95627618d40387ac527dc3ba061b1c` | 用于核对已采用的文件操作检查点与 pi-ai 序列化来源 |

使用 Git 锁定树的 blob/mode 与实际文件比较，沿用同步工具的生成物/依赖排除规则；另外解析补丁 target blob、清单文件列表及 `git apply --numstat`。没有对上游执行 reset、checkout、record 或生成新的源码副本。源码包括 TS/TSX/JS/Python/CSS 等；测试优先归入 tests、fixtures、snapshots；文档包含 docs 下生成目录，不能把生成目录的大量差异算成手写产品代码。

DSH 有 3 个 Windows `.cmd` 原始 blob 差异：Git 树用 LF，工作目录用 CRLF，`.gitattributes` 明确 `eol=crlf`；规范化后内容相同。原始比较 683 文件，语义清单统计排除这 3 项后为 680。

## 差异分布（删除前快照）

| 来源 | 实际差异 | 源码 | 测试/夹具 | 文档/生成文档 | 配置/构建/元数据 | 已记录 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DSH | 680 | 339 | 199 | 106 | 36 | 667 |
| Open Terminal | 17 | 8 | 5 | 1 | 3 | 17 |
| Terminal 管理器 | 14 | 6 | 4 | 2 | 2 | 14 |

DSH 差异涉及 96 个 packages 子包，其中 85 个有源码文件差异；这是文件分布，不代表每个包都重写了实现。DSH 新增源码文件 63 个；所有新增文件（含文档/测试/配置）104 个。补丁中源码净增约 10,661 行（+12,549 / -1,888），不能直接归因于独立手写：包含组件样式、图形、移植插件代码和集成适配。

主要产品差异集中在 client：源码 224、测试 131、文档 47、配置 18；其次是 llm（19 个源码文件）、session（15）、api（14）。迁移目录保留既有前代实现，不应把版本迁移文件当垃圾批量删除。

| DSH 子包 | 源码 | 测试/夹具 | 文档 | 配置 | 总数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| client/ui-primitives | 45 | 32 | 4 | 2 | 83 |
| client/ui-chat | 47 | 18 | 4 | 2 | 71 |
| client/ui-conversation | 24 | 14 | 3 | 2 | 43 |
| client/ui-sidebar-files | 20 | 9 | 3 | 2 | 34 |
| api/session-controller | 14 | 8 | 3 | 2 | 27 |
| client/ui-model-selection | 8 | 3 | 3 | 2 | 16 |
| client/ui-sidebar-documentpreview | 6 | 7 | 3 | 0 | 16 |
| client/ui-sidebar-right | 8 | 5 | 3 | 0 | 16 |
| llm/llm-pi-ai | 8 | 4 | 3 | 1 | 16 |
| client/ui-attachment | 8 | 3 | 3 | 0 | 14 |

## 补丁完整度风险

DSH 为 **source-mismatch**，但 patch hash 和上游 SHA 匹配；Terminal 两个补丁状态均为 ok。当前 DSH 修复正在进行，尤其连接风暴修复尚未冻结，不应为“通过检查”擅自刷新清单。

采集时 43 个已记录文件内容又发生变化；另外 13 个真实新增差异尚未在清单中（加上前述 3 个 CRLF 项，原始比较显示 16 个）。这些主要是当前工作区引用、上传、图标及侧栏修复，并非锁定上游改变。未记录项为：

```text
packages/client/ui-dockkit/src/components/TabPanel.tsx
packages/client/ui-sidebar-files/src/client/FilesTitle.tsx
packages/client/ui-sidebar-files/src/client/reference.ts
packages/client/ui-sidebar-files/src/client/store.ts
packages/client/ui-sidebar-files/tests/face.client.spec.ts
packages/client/ui-sidebar-files/tests/files-body.client.spec.tsx
packages/client/ui-sidebar-files/tests/files-title.client.spec.tsx
packages/client/ui-sidebar-files/tests/reference.client.spec.ts
packages/client/ui-sidebar-files/tests/store.client.spec.ts
packages/client/ui-sidebar-files/tests/workspace-actions.client.spec.tsx
packages/client/ui-sidebar-right/src/client/shell/ExpandButton.module.css
packages/client/ui-sidebar-right/src/client/shell/ExpandButton.tsx
packages/client/ui-sidebar-right/src/client/shell/SidebarRight.module.css
```

本审计随后删除的 4 个孤立文件原本也在旧补丁中，最终发布者必须在所有修复冻结后重新 record/verify。**目前的旧补丁不能证明当前构建包含全部新修复。**

## 已确认的冗余：本次已删除

`client/ui-primitives/src/document/` 中以下 4 个新增模块只有彼此引用，没有任何当前产品 import、注册、命名 export 或测试消费者：

```text
sheet-preview.ts
sheet-preview-data.ts
sheet-preview-parse.ts
sheet-preview-worker.ts
```

证据：全 `wangh/backend/src` 及 DSH 源码/测试检索 `readSpreadsheetPreview`、`PreviewWorkbook`、`parseSpreadsheet`、`sheet-preview-*`，只命中这 4 个文件；primitives 的 `src/index.ts` 不导出它们；`tsdown.config.ts` 只以 `index.js` 和 `markdown/document-preview-worker.js` 为静态打包入口，package 的发布 files 也没有 sheet Worker。通用 `./src/*` 开发子路径能寻址源码，但没有任何实际消费者。现有 Excel 注册在 `ui-sidebar-documentpreview/src/client/excel/index.ts`，使用 `excel/parse.ts → worker.ts → convert.ts`；其独立 worker 和发布入口完整存在。

父代理授权并与 client 审计代理确认后，已删除这 4 个文件，共 **109 行**；同时删除 `ui-primitives/package.json` 的专属 `xlsx` devDependency 和 pnpm-lock 中该 importer 的 xlsx 条目。另清理这 4 个模块的 **18 个**精确匹配的旧 `lib/types/document` JS/声明/map 及 `lib/sheet-preview-worker.js(.map)` 构建残留，以及 `ui-conversation/lib/types/client/skeleton` 下没有对应源码的 **12 个**同名旧生成文件，避免把无人消费的旧声明再次打包。两个包内相关生成残留已清空。**保留**实际 Excel 包的 xlsx 依赖、Worker、renderer 和所有现有测试。没有为了清理而重新实现 Excel。

检查：`tsc -p packages/client/ui-primitives/tsconfig.json --noEmit --tsBuildInfoFile /tmp/wanglabai-reuse-primitives.tsbuildinfo --pretty false` 通过；静态校验确认旧模块和专属依赖已移除、实际 Excel 依赖仍在；相关 JSON/lock 的 `git diff --check` 通过。没有运行全套。

## 未闭合接入风险：搜索（已报主代理，不擅自删除）

新增 `packages/web/web-search-deepseek/src/hosted-provider.ts` 有 592 行，支持多个协议；全 `wangh/backend/src` 检索 `HostedSearchProvider`、`hosted-provider`、`HOSTED_SEARCH_PROVIDER_ID`，只有文件自身命中，没有产品 import/实例化/命名出口或测试消费者。

但是 `wangh/runtime/wanglab.patch.yml:116` 明确选择 `searchProvider: model-hosted`；`web-search-deepseek/src/index.ts` 只实例化并注册 `DeepSeekSearchProvider`（`deepseek-official`）。`backend/open_webui/test/unit/test_wangh_search_composition.py:34` 只校验 model-hosted 配置文本，不能证明实际 Loader 注册成功。

这不是可直接删除的垃圾候选：配置宣告了真实需求，但提供者未闭合。已向主代理及 client 审计代理报告，由搜索/运行时 owner 检查实际 composition、身份路由与可执行调用，再选择接上现有 provider 或移除无效配置；本审计没有修改搜索。

## 确认复用的链路，不应误删

| 功能 | 实际引用证据 | 来源与处理 |
| --- | --- | --- |
| 表格 CSV/复制 | OpenWebUI `src/lib/utils/table-export.ts` 直接 re-export DSH `ui-primitives/src/markdown/table-export.ts`；React `TableBlock.tsx` 也调用同一文件 | 格式来自本地 OpenWebUI `MarkdownTokens.svelte` 的 quoted-cell/BOM 方案。当前是共享实现，不是两套导出器 |
| 选择内容复制 | `ui-chat/message-copy.ts` 调用 `message-copy-markdown.ts` | 已注明移植 `dsh-message-copy-enhance 0.2.1`、保留 MIT 许可，不是独立杜撰 DOM→Markdown 转换器 |
| Word 公式复制 | message-copy 和 table-export 都调用 `ui-primitives/clipboard-html.ts` | 一个语义 HTML/MathML 处理器供多个消费者使用；Office 的局部兼容处理仍属本地适配，不能说整段来自 Codex |
| 普通 Markdown/公式 | chat 与 TextPreview 使用共享 primitives Markdown；LaTeX 文档转换使用 unified-latex，再进入共享 renderer | 并非新增第二套 Markdown parser；document-preview 的 Worker/LRU 生命周期仍是本地适配代码，需归实际 owner维护 |
| DSH PDF/Excel 预览 | `ui-sidebar-documentpreview/pdf`、`excel` 及 `tsdown.config.ts` 不在本次实际差异列表中 | 原生 DSH 预览保持复用；该包仅 6 个源码差异，集中 TextPreview、code 编辑及 document 数据协议 |
| 工作区 @ | `ui-sidebar-files/index.ts` 引用新 `reference.ts`；后者调用既有 `formatFileMention` 与 `slash/input-insert-reference` | 扩展原有输入语法/事件，而非新建上传或引用协议 |
| 生图 tool | session-controller `agent.ts` 安装 `imageGenerationTool`；它复用 `wanghToolDefinition` HTTP bridge | 有实际运行消费者，不能因为新增文件就删除；认证执行器与通用注册器仍是本地整合需求 |
| 压缩 | llm-pi-ai `adapter.ts` 引用 native-compaction；该模块调用 pi-ai Responses serializer/transcript；summarizer 引用 Pi-derived file-operations | 保留提供者自己的序列化与压缩策略；不应另建通用自写消息序列化器 |
| 连接嵌入元数据 | connection/index.ts 导出 embed 模块；其职责是 host→frame 验证、地址/模型/标题元数据 | 不等同于第二个完整 transport；连接 generation 仍应归 connection。实际 P0 风暴由专项代理处理，本审计未改其生命周期 |
| Agent 空闲回收 | session-controller/agent.ts 实例化 SessionAgentLifecycle | 当前持有官方 AgentHandle、等待 retirements 后恢复身份；是有明确消费者的附加资源回收 owner，不是可按名称判断的“冗余状态机” |

## 本次结论的边界

明确删除了无消费者的重复 Excel 源码；明确指出搜索 provider 的消费者链不闭合、旧补丁不能代表正在修复的源码。没有把“已对比文件”表述成全产品视觉验收、速度验收或 P0 已解决。前端、后端及工作区各专项代理的实际消费者审计，应与本清单汇总后再冻结发布，不能用文件统计替代行为检查。
