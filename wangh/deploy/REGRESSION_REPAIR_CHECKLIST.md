# 0.8.0 回退修复清单

本清单记录本轮用户反馈与处理状态，不是版本说明。源码修复与生产上线分别记录；不得把局部检查通过写成全部问题已解决。用户已授权直接复用、修改 subproject 代码，优先接回现有实现。

当前生产已更新为 `0.8.0-20261007-032639`，最终结果见末节；中间各节保留原阶段状态。

## 本批上线记录（2026-10-07 00:06）

- 发布 `0.8.0-20261006-233410` 已部署主端口 3001；WebUI、四个 Worker 健康，公网及主端口版本一致。下面各节的“未部署／待验”保留为历史阶段记录，本节说明本批的最终状态。
- DSH、WebUI、Worker、Executor 已完成构建与打包一致性核对。隔离完整宿主复验为 24/25，剩余工作区用例修正旧选择器后单独 1/1 通过；覆盖新建／历史、编辑／分支、Chat→Work→Chat、搜索、附件、设置、公式、主题、工作区上传／预览／下载。期间没有修改产品代码，三轮均无浏览器控制台、页面或 HTTP 4xx/5xx 错误。
- 隔离环境复验的新建冷启动 1126ms、历史冷启动 1237ms；热切换中位数分别约 151ms、191ms。这些是固定本地提供方的界面时间，不代表真实模型或生产并发延迟。
- 迁移合并当前 0.7.3 与保留的 0.8.0 历史，候选包含 23,658 个会话；47,216 份历史文件逐 SHA 核对，65 个家族会话原生转换通过。两代附件取并集，冲突历史保存为恢复分支；停写后最终历史增量为 0，凭据 4/4 通过。旧卷、旧镜像和迁移备份保留，未回滚数据库。
- 上线后主端口登录页及其实际请求无控制台错误；WebUI 与四个 Worker 的启动日志未发现错误。完整对话业务在同一构建的隔离宿主验收，未冒称做过生产付费模型或 Windows Office 验证。
- 证据：`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261006-233410`；备份：`/home/SATA/WanglabAI/backups/reupgrade-0.8.0-20261006-233410`。版本说明文件未修改。

## 本批对话加载与渲染修复（2026-10-06，源码阶段记录）

- [x] **首次会话阻塞根因**：首次 JSONL 文件锁为检测 libc 调用了完整 `process.report.getReport()`，实测阻塞事件循环 3472.9ms。原生入口改用仓库已有的 `detect-libc` ELF 检测，保留 flock 的竞争、释放和平台校验。同一隔离 Worker 的首次 `session/selectModel` HTTP 从 3466.5ms 降至 10.51ms；这不是整页加载时间。证据：`/home/wanglab/.cache/wanglabai/acceptance/20261006/initialization-diagnostic/report.json`。先前生产 12 秒 settings 超时未独立复现，隔离首次写入为 124–138ms。
- [x] **对话失败兼容**：按新版真实签名区分 `session/history.address` 与 `session/projections.sessionId`；恢复逻辑兼容新旧 settings、preset、model 错误码；`bindModel` 复用 `selectModel` 的模型错误转换，失败保留旧绑定。后端 16 项和 DSH host 9 项定向检查通过，没有重写分支／编辑引擎。
- [x] **加载中切换目标**：主对话及搜索预览在旧文档未就绪／失败时立即启动最新目标；只有更换文档才更换 iframe，以隔离迟到消息。已初始化后的模型、语言和历史切换仍复用界面。实际 Svelte 组件浏览器检查覆盖冷切换、失效初始模型修正、旧窗口消息拒绝、常驻历史重绑，以及搜索的 runtime-ready／rebind 握手。检查脚本为 `acceptance/surface-lifecycle.mjs`，没有服务、生产数据或模型调用。
- [x] **主对话和搜索设置一致**：共用 `createDshPreferencesMessage`，补齐语言、对比度、字号、宽度、背景和代码预览偏好。支持语言限定实际维护的 English／简体中文；搜索结果切换撤销迟到的图片／文件弹窗。设置消息 25 项、语言 5 项定向检查通过，两宿主组件均成功编译。
- [x] **模型显示和附件恢复**：默认模型投影统一使用公开模型 ID，模型图标回退已有分组图标；`+` 只保留文件／文件夹上传，文件夹内图片保留目录路径。按文本粘贴只在附件就绪且可编辑时出现；输入框继续复用原 editor、展开动画及换行提示。模型目录 4 项、浏览器插件 25 项、附件 13 项和上传分类 2 项检查通过。
- [x] **减少重复渲染**：代码预览时停止不可见的 Shiki 源码高亮；离屏自动预览复用既有可视区域激活逻辑；折叠时卸载并取消转换。10 项定向检查和 ui-primitives 类型检查通过；现有公式、Office MathML、表格／CSV、图片复制链保留，没有新增渲染器。
- [x] **集成边界**：DSH client 全项目类型检查通过；本批主对话和搜索实际组件生命周期检查通过。生产 WebUI 和四个 Worker 复核仍为健康的 `0.7.3-20260930-133128`。本批未构建新镜像或部署；完整新版宿主的最新整页耗时、全屏视觉和 Windows Office 粘贴效果未冒称通过。版本文件未改动。
- [x] **升级补丁保留**：DSH overlay 已重新记录并通过 `check --source dsh`，包含原生文件锁修复与本批客户端改动；补丁 SHA-256 为 `38367efd67ddf217a61ca48a83972f8a2a509718386151dbf4fb88673304e85f`，未改锁定的上游版本或移除既有源码。
- [x] **最终定向复核**：宿主桥、Office 缓存／桥、设置工具和快捷键共 80 项通过；主对话与搜索生命周期浏览器检查通过。既有完整宿主脚本的旧 Commands 菜单操作同步为附件菜单两项及原生 `/` 入口，保留草稿／选区断言；本批仅做该脚本语法校验，没有把旧构建上的完整运行算作最新源码验收。

**历史状态（2026-10-05 回退后）**：当时生产恢复 `0.7.3-20260930-133128`；截至 2026-10-07 的最新上线状态见本文顶部。不能用先前的构建／容器健康检查代替分支、工作模式和真实浏览器业务验收。

**2026-10-06 继续修复**：详见 [完整宿主验收](audits/2026-10-06-host-acceptance.md)。新对话创建／follow 重叠、展开位置、Plus 菜单、实际语言／宽度／高对比消费者及空编辑轮次已修复；完整宿主另外查出网关 gzip 响应和新版 create 缺失 `created` 字段的实际兼容错误，已修复。三轮 Chat→Work→Chat 的实际发送和完成已通过。文件夹最终补验确认草稿、单个附件、模式、权限及 Plan 往返保留，标题落库与侧栏／标签页刷新通过；同时修正模式事件过滤、附件同步重入和状态投影接口误用。匹配冷测仍约 4.5 秒，首次模型选择占约 3.3 秒，不能宣称冷启动全面提速。此前所有“待验”是当时状态，不代表后续已经完成的工作仍缺失；生产继续保持 0.7.3。

## 0.7.0 对照后的设计与性能恢复（2026-10-05，新增源码尚未构建上线）

- [x] 模式菜单恢复名称加用途说明，保留 Chat／Work 语义颜色；移除不符合 WangH 实际用途的旧“快速开发／Shell”措辞，使用按所选语言显示的简短说明。
- [x] 左侧刻度恢复按住拖动连续导航，保留横线长度、触控／键盘操作及新版虚拟化；旧最多 50 点概览没有恢复，不再用“外观恢复”代替全部交互恢复。
- [x] WangH 嵌入正文标准档恢复 748px，实际设置仍为标准／较宽／全宽三档。
- [x] 流式公式恢复闭合后即时排版，保留未闭合原文、冻结块与新版增量高亮；137 项不重复定向检查及 ui-primitives 类型检查通过。
- [x] 待发送 Office 附件接回已有缓存。DshSurface 拥有缓存，FileItemModal 注入转换回调，关闭不丢转换结果；切换账户／会话／工作区会清理缓存和弹窗。沿用现有并发合并、容量上限与内容散列，11 项 bridge/cache 检查通过，两个 Svelte 组件编译无警告。
- [x] 工作区监视复用成功读取方式，静止目录退避至 6 秒，并由现有文件操作失效／步骤结束事件唤醒；83 项 RPC/cache 定向检查通过，事件最后调整后的 5 项检查通过。
- [x] 清除源码目录内 56 个有对应 TypeScript 源码和 source map 的未跟踪编译产物（约 537 KiB）；未删除测试源码。DSH 本地 overlay 重新记录，保留所有既有源码改动。
- [ ] 新对话空白快路径仍未恢复：需要保持新版 follow 的历史、投影与助手流基线，不能靠提前 ready 跳过。
- [ ] 完整宿主视觉、冷／热历史实际耗时及 Office 实际粘贴仍待验收。本轮没有更新生产镜像、数据卷或版本说明。

详细对照与实际设计消费者见 `wangh/deploy/audits/0.7.0-comparison-summary.md`。此前完整构建只覆盖此前源码，本节新增修复没有被记为已构建或已上线。

## 本轮收尾（2026-10-05，源码构建完成，未部署）

- 历史打开等待已有目录发现，检查真实 follow 打开状态后再向宿主报告就绪；持久历史不再等待重复 Agent 创建。分支、重载及 Chat／Work 双向切换在真实 DSH HTTP／WebSocket 与同源 iframe parent 夹具中通过，夹具不等同完整 OpenWebUI 宿主。
- 搜索按已授权的 session id 交集读取和核对，避免扫描其他用户全部历史；索引首次重新打开或持久化服务替换时重新验证，不能把不同来源的相同 revision 当成内容未变。75 项 SQLite／query、27 项 controller search 及 1 项真实 JSONL Loader 检查通过。
- 共用文件弹窗恢复自适应及源码／预览的明确分工，DOCX 复用已有转换器；PDF 改为可见页及邻页绘制，离屏释放 bitmap。补齐绘制被取消后恢复原缩放／宽度时遗漏重绘的竞态，保留原导航。PDF 仍在完整下载后开始解析；Office 实际粘贴及完整宿主的像素、延迟验收尚未完成。
- DSH host／client 类型检查、完整 DSH 构建及 WebUI 生产构建通过，日志：`/tmp/wanglabai-dsh-repair-final-types.log`、`/tmp/wanglabai-dsh-repair-final-20261005-build.log`、`/tmp/wanglabai-webui-repair-final-20261005-build.log`。新增浏览器回归按现有 host／client 编译分工注册，没有删除检查来绕过构建失败。
- DSH 与 OpenTerminal 本地 overlay 已重新记录；没有更新生产镜像、数据卷或部署配置。移除本轮 PDF 临时验证脚本／HTML，保留正常回归源码、构建日志和迁移备份。主端口复核仍返回 `0.7.3-20260930-133128`。
- `VERSION_NOTES.md` 本轮哈希保持 `3d01a6fc31477775c4c7d1b1bf640ae8d5b62288ed2d71a7de4a6526b29e7af4`。全仓 diff 检查仍包含上游 `vendor/cosmokit/README.md` 的既存行尾空白，未改无关 vendor 文档；本轮定向 diff 检查通过。

## 回退后 P0 收尾（主代理，未部署）

- Work 指令发现限定当前工作区，停止探测其他对话的父目录。技能发现同时限定 cwd、关闭共享用户目录扫描；远程工作区尚未激活时仍提供内置技能，未完成的目录结果不缓存。
- Chat／Work 重新组合后恢复本会话的工具限制，内部指令不再被误判成排队的用户消息。真实排队消息仍阻止切换；个人默认值仅应用于新对话，已有会话切换保留工具选择。
- 终端启动失败已在独立空白 Executor 中复现为 `Can't mount proc on /proc`。修正 Docker proc 子挂载配置，保留原生 bwrap 的私有 PID/proc、只读根与工作区写入权限；未通过删除隔离参数修复。容器指纹与复用校验纳入对应安全配置，侧栏 shell 同样启用私有 PID。既有侧栏临时目录仍按执行器共享。
- 模式／技能／指令定向检查通过；终端配置 10 项通过，运行时路由与取消 6 项通过。实际空白 Executor 的只读拒写、工作区内可写／外部拒写与 PTY 启动、退出均通过。未连接生产数据或调用付费模型。
- DSH 完整构建和 WebUI 生产构建通过，日志为 `/tmp/wanglabai-dsh-repair-20261005-build.log`、`/tmp/wanglabai-webui-repair-20261005-build.log`。本轮未更新镜像、未部署、未新增预览端口；临时验证容器和目录已删除。
- **尚未验收**：新版真实浏览器完整业务流程、长历史加载耗时和 Office 实际粘贴；不能将上述局部检查写成所有反馈均已修好。0.8.0 状态卷和迁移备份保留，下一次部署前仍需处理回退期间的新旧历史合并。

## 运行故障（image_tool_execution）

- [x] **P0 Work 无法运行**：`wanglab-executor-fs: executor route failed: Agent run not found`；源码已核对 native session、当前 run、执行器路由与权限，不通过放宽鉴权绕过；待本批部署验证。
- [x] **对话下载失败**：已复用左侧历史菜单与 native 历史转换；待本批部署进行真实浏览器下载验收。
- [x] **结束后仍转圈**：源码已使用最新轮次结束事件关闭运行指示；定向回归通过，尚未上线。
- [ ] **已有正文但界面未显示**：原始历史及重连快照已有正文，继续核对实时投影；不得与转圈修复混为一谈。
- [ ] **切换／新建对话、工作区及搜索迟缓或失败**：核对原有常驻 iframe、按轮次加载、搜索与缓存链路，避免重复加载整个运行时。

补充处理记录（源码状态，尚未上线）：

- [x] **P0 Work 执行器路由修复**：文件与进程执行器优先读取当前作用域的模型选择绑定，再回退历史请求配置；覆盖首轮无 request header、历史旧 run 与切换当前 run，5 项定向运行时测试通过，鉴权不变。
- [x] **对话下载恢复**：重新启用 native `session-log-download`，沿用左侧菜单已有 `/api/session.export` 与 OpenWebUI chat/session 所有权校验，不增加第二套导出实现；尚未进行真实浏览器下载验收。
- [x] **图片完成通知与标题**：完成通知投影为纯文本，纯图片回复显示“图片生成完成”，通知标题订阅后到达的真实会话标题；通知／搜索 7 项定向测试通过。
- [x] **图片回复复制**：沿用原复制按钮，复制已渲染图片的 PNG 与富文本，宿主拒绝图片剪贴板时回退原富文本／纯文本；图片复制相关 8 项定向测试通过，尚未验证真实 Word／PPT 粘贴。
- [x] **GPT-5.5 残留静态价格**：移除已停用的 `gpt-5.5` 静态展示价，保留历史模型标识与按结算时金额读取的账单；生产 backend/src/runtime 搜索无其他该型号静态引用。价格快照回归增加 unavailable 断言；依赖隔离的价格检查通过。
- [x] **Claude Sonnet 5.5 预留核对**：现有 `claude-sonnet-5` 家族判断可匹配未来 `claude-sonnet-5-5`，保留现有 instant／effort 分支；没有新增未经确认的型号、价格或 adaptive 协议假设。6 项价格／家族判断断言通过；完整 Python 定向测试因当前 `.venv` 缺少 `typer` 在收集阶段受阻。
- [x] **Chat／Work 技能可见性核对**：全局基础技能行关闭，由 preset 挂载；Work 挂载 `skill-filesystem`／`tool-skill` 并在工具可见时注入技能目录，当前 minimal Chat 未挂载两者；Loader／SessionCapabilities 已验证，待本批部署验证。
- [x] **Chat 原生工具／指引缺口修复**：确认 Chat 不应增加技能和子代理；minimal 复用 Work 的 `tool-fs`／`tool-fs-search`／`tool-web` 注册，删除 `persona.complete: true`，保留 `includeRuntimeContext: false`。真实 Loader＋SessionCapabilities 定向测试与提示词快照通过：默认包含 read／write／edit／glob／grep／web_fetch，search 开关同时过滤 schema 与原生指引，preset 同名 persona 遮蔽全局身份。Work 技能目录与按需加载链保持；额外 persona 12 项测试中 11 项通过、1 项因旧 DeepSeek 身份预期受阻，已交主代理统一身份预期。
- [x] **定向验证收尾**：按主代理确认，将 persona 旧身份断言同步为 WangH，单独重跑原失败用例通过；主代理使用已有生产依赖的只读容器完成 22 项价格／账单测试，本地 `.venv` 缺依赖不再阻断本项验收。
- [x] **Chat 压缩能力接回**：minimal 复用 standard 的 compaction group（`compaction-basic`、`command-compact`、`tool-result-pruner`，阈值 8192／4096／1024），保持 `compaction` 与 `toolResultPruner` agent realm 隔离；真实 Loader 测试确认 Chat／Work 各自拥有 `/compact` 与独立服务，宿主无全局 compaction，自动压缩服务配置保持原策略。
- [x] **0.6～0.7 运行链复核证据**：旧版说明的 Chat 文件执行／手动与自动压缩对应本轮查出的三个 preset 注册缺口，现均接回现有实现；未将注册缺失误判为需要改写引擎。`wanglab-executor-fs.mjs:30`／`wanglab-executor-subprocess.mjs:33` 读取当前绑定；`agent_runtime.py:218` 仍核对 run、用户及 Harness session 后签发执行器能力。`ChatMenu.svelte:65` → `dsh_web.py:6484` → native session export 服务链完整。账单 `credits.py:110`／`:116` 按已捕获金额与倍率读取，GPT-5.5 的剩余全仓命中仅测试、历史说明及部署补丁中的测试，不作为活动目录暴露。
- [x] **压缩与身份窄测**：`minimal-capabilities.spec.ts`＋`system-prompt.spec.ts` 共 53 项通过；前者实际执行空历史 `/compact`，Chat／Work 均返回正常无可压缩历史结果，不触发模型付费调用。待集成验收仍包括真实侧栏 ZIP 下载、Word／PPT 图片粘贴、真实长会话压缩与构建产物；不把这些尚未运行项目记为通过。
- [ ] **代码块点击运行（发布窗口审计）**：当前嵌入终端复用账号／chat／workspace／slot 租约，`embedded.tsx` 仅暴露 create／connect／close，`EmbeddedTerminalPanel.tsx` 的私有 socket 只转发 xterm 原始输入；没有接收代码块的命令入口或 shell-ready／命令完成协议。后端 `create_dsh_chat_terminal` 会复用仍存活的同 slot PTY，因此不能把 WebSocket OPEN 当成 shell 空闲后直接发送代码＋回车。独立 DSH 的 `TerminalView.write()` 不用于嵌入执行器路径，不可绕过去调 Host-local shell。按主代理限定停止本项业务实现，未添加假运行按钮；后续需明确目标终端、用户点击后的单次交付、切账号／会话失效与断线不重放，保留现有复制／编辑／预览。

## 设置、模型同步与模式（image_options_review）

- [x] **偶发设置打不开**：旧 Modal 销毁不再写回关闭状态，DOM 清理幂等；设置模块复用加载 promise。源码编译通过，尚未上线。
- [x] **主题与语言下拉不一致**：复用 SegmentedControl，保持即时生效与双语；尚未上线。
- [x] **用量弹窗“提供方／模型”**：改为“模型／Model”，不改变账单数据；尚未上线。
- [x] **选择模型后欢迎页文案、图标未更新**：使用当前模型元数据；没有描述时清空旧内容；已有 embed/catalog 定向回归。
- [x] **Chat／Work 与工具指导**：使用最新版模式和工具提示机制，保留按启用能力注册的工具说明；只移除 DSH／深度求索的助手身份标识，不替换真实模型名称，不再对照旧提示词。
- [x] **设置实际生效**：发送快捷键、消息展示、工具详情、代码设置、粘贴阈值与持久化均已核对实际 consumer；粘贴选项为 512／1024／2048／4096，默认 512；待本批部署验证。
- [x] **设置内查看更新**：现有 Changelog 内容抽为共享组件；设置直接内嵌，原更新弹窗复用同一组件，不再关闭设置后另开弹窗。Svelte 编译通过，尚未上线。
- [x] **宽度与长文字编辑**：宽度由设置控制；长文字编辑与原生选区快捷键已有定向回归；待本批部署验证。

## 交互与呈现（image_tool_ui）

- [x] **长文字输入展开／收起**：在原有 Lexical editor 上恢复工具栏入口，只改变同一 scrollport 高度；新增验证同一 DOM、草稿和选区保留、Ctrl+A 全选与 Shift+Enter 换行，InputBar 100 项通过；尚未上线。
- [x] **侧栏重复入口**：嵌入模式直接使用已有文件／终端侧栏，不再展示重复开始页卡片；定向检查通过，尚未上线。
- [x] **代码自动渲染与预览冲突**：统一源码／预览入口，全局默认由通用设置控制；复制保持源码，编辑保存到对话。
- [ ] **代码区运行入口**：完成运行链路审计但未虚接按钮。旧 Svelte CodeBlock 的 `run-code-button` 实际仅用于 HTML／SVG 预览；遗留 `executeCode()` API helper 指向 `/utils/code/execute`，但当前后端没有对应路由，也没有任何调用者。当前 DSH CodeBlock 与工作区源码编辑器都没有受控 run callback。现有安全运行路径只有侧栏 Terminal 的账号／对话租约 WebSocket，缺少代码执行的 UI 交接与一次性提交协议，待后续接入现有终端后再支持相应语言。
- [x] **文件预览与回收站**：图片复用 panzoom 并限制可视区；HTML／Markdown／代码显示源码／预览；PDF 保留原 viewer；回收站在永久清理前沿用 workspace 所有权校验读取原始 payload。

设置／预览定向验证：2026-10-05 `test_gateway_trash.py` 20 项通过，覆盖回收站字节、跨工作区拒绝、永久清理与符号链接；六个改动的 Svelte 组件编译通过。全局 svelte-check 仍有 84 文件 312 个错误，不能称全局类型检查通过。PDF 与 Word 均消费统一的 `contentUrl`，回收站 URL 含 `trash_id`，没有第二套转换接口。发送快捷键、粘贴阈值、消息布局、代码设置、忙时发送与宽屏均已找到实际消费路径；工具详情默认已与 reasoning 折叠隔离，并保留 reasoning 手动选择；disclosure / reasoning 定向回归 29 项通过，新增偏好范围回归后 disclosure 4 项通过。

- [x] **自动换行状态不清楚**：悬浮和无障碍标签显示当前开启／关闭，与通用设置同步；尚未上线。
- [x] **LaTeX、Markdown 与 Word／PPT 复制链保留**：静态确认仍走统一 Markdown／KaTeX `htmlAndMathml`；剪贴板保留原生 MathML、TeX annotation 和 Word 标签公式布局，没有第二套渲染器。既有 renderer/cache 297 项通过；本机未实际打开 Office 验证粘贴效果。
- [x] **图片能力配置**：缺省为 1K、可选质量和可选比例；未启用图片输出时选项可见但禁用；保留显式配置。
- [x] **模型列表图片能力可见**：从真实能力配置显示 2K／4K、可变比例，实际 DSH 模型选择器已接入；定向 model-select 回归通过。
- [x] **压缩入口与位置**：原输入区上下文百分比旁恢复 Compact 图标，复用 Modal／Button 确认与 StateDot 进度，通过 `session.command('/compact')` 执行既有命令；保留当前草稿，运行中禁用，确认／取消／进度定向回归通过；尚未上线。
- [x] **费用点击无内容**：统计弹窗按模型去重合计，忽略小于 1e-6 的项目；保留输入、输出与缓存统计；22 项后端、44 项 UI 定向测试通过，待本批部署验证。
- [x] **Chat／Work 颜色、按钮、字体与刻度**：恢复已有风格和左侧刻度拖动长度，保留新加载逻辑；不新增重复组件；待本批部署验证。
- [x] **附件与拓展控制及四菜单统一**：上传、权限、Chat／Work 和拓展共用 Menu／MenuSurface 的圆角、雾化、行高、hover、阴影、外部关闭；统一正常字重与向上展开。上传触发器进入真正 Menu anchor，修复再次点击不能关闭。嵌入模式单次共 20 附件、单件 50 MB，含图片；workspace 512 MB 不变。最近 InputBar／权限／模式 137 项通过；尚未上线。

## 回退审计证据（2026-10-05）

| 分类 | 证据与路径 | 结论 |
| --- | --- | --- |
| 保留 | `ui-conversation/README.md`：Conversation 与常驻 composer 仍由该包拥有；`ui-chat` 仅注册具体 Chat target | 迁移是分包职责调整，不是功能误删 |
| 保留 | `ui-conversation/src/client/input/editor/view-binding.ts`：快捷键、长粘贴阈值；`ui-chat/src/client/apply.ts`：代码显示、详情折叠 | 设置仍有实际 consumer |
| 迁移 | `ui-chat/src/client/chat/*` 与 `ui-tool/src/client/tool/*`：Chat node hook 由 ui-chat 注入，工具行在 ui-tool 消费 | 沿用 slot 注入链，未复制 renderer |
| 本轮修复 | `src/lib/components/common/FileItemModal.svelte`、`backend/open_webui/routers/agent_files.py`、`wangh/runtime/gateway.py` | 源码／预览、原始 PDF/Word、回收站 payload 接线补齐 |
| 本轮修复 | `src/lib/components/common/Modal.svelte`、`src/lib/components/skills/SkillMarket.svelte` | 市场鼠标打开不抢 X 焦点，键盘 focus-visible/Tab/Escape 保留 |
| 保留 | `wangh/dsh/packages/client/ui-chat/src/client/message-copy.ts`、`message-copy-markdown.ts`、`ui-primitives/src/clipboard-html.ts` | Markdown／公式／MathML 复制仍走单一事件入口；`ui-conversation` 中同名旧文件删除属于向 ui-chat 的职责迁移 |
| 保留 | `wangh/dsh/packages/client/ui-sidebar-files/src/client/useUploadQueue.ts`、`UploadProgressList.tsx`、`ui-sidebar-terminal/src/client/EmbeddedTerminalPanel.tsx` | 上传队列与终端面板已位于新 sidebar 包；旧 ui-conversation 文件删除不是功能缺失 |
| 保留 | `Dockerfile:126-135`、`wangh/dsh/packages/bundle/web-app/cordis.patch.yml:495-502` | bundled skills 复制到 `/opt/wangh/bundled-skills`，skill-filesystem 注册仍在 bundle；市场仅发起既有 `skills/list`／`session.selectSkills` 链路 |
| 已审查 | 现有 diff 包含底座升级；HEAD 仅为旧 0.7.0，不能作为 0.7.3 基线 | 本批按功能链路审查并构建，没有恢复已迁移的旧重复组件 |

## 集成（主代理）

- [x] 已审查本批子代理改动；跨端类型、设置消费和运行时注册通过定向检查及完整构建。
- [x] 完成改动相关检查、WebUI／DSH 构建，以及最终镜像启动与模块资源确认。
- [x] 部署 `0.8.0-20261005-070020`；主端口版本一致、服务健康、原数据卷保留，VERSION_NOTES.md 哈希未变。
- [x] 清除已确认的旧依赖临时目录、两套运行时打包目录及 596.2 MB Docker 构建缓存；保留源码、当前及上一版 0.8.0、0.7.3 镜像和迁移备份。无悬空镜像需删除。

只读清理候选：`build/`（110M）与 `.svelte-kit/`（116M）是当前构建产物，暂不删除。旧构建日志 `/tmp/wangh-dsh-build-20260924-final.log`（268K）、`/tmp/wanglabai-071-webui-build.log`（108K）可列入部署后清理候选；本批 `070020` 日志保留作验收依据。`/tmp/wanglab040-desktop-node-modules-old`（1.7G）、`/tmp/node-compile-cache`（1.8G）及 `/tmp/tmp.XsPNwqXl4I`（1.1G，仅 package.json/node_modules）为依赖／缓存清理候选，需确认无进程使用；`/tmp/tmp.YdXBoB7EPZ`（1.4G，含 core/core.zip）来源未证实，按源码／备份保留。未执行删除。当前及 0.7.3 镜像均保留。

构建状态：发布标签 `0.8.0-20261005-070020` 已启动正式构建，尚未记为上线。首次 DSH client tsc 暴露 UseDisclosure 公共接口与内部 version 参数混用，已统一公共签名并保留内部状态函数；disclosure／reasoning 30 项定向回归通过，等待统一构建重跑。

## 本批部署结果（2026-10-05 07:35 CST）

发布 `0.8.0-20261005-070020` 已上线；WebUI、四个 Worker 健康，主端口 3001 的 health、API 版本及前端 build metadata 一致。以上标记“源码完成／待上线”的修复已包含在本批镜像；不将未做的真实 Office 粘贴或全部业务端到端验收标记为通过。

新增确认的性能修复：模式目录的多个界面共享同一连接代进行中的请求，设置变更与重连使旧结果失效；133 项定向测试通过。DSH 完整构建与 WebUI 生产构建均通过，原 client tsc 接口问题已解决。镜像启动检查通过，实际提供的三组 bootstrap/preload 资源可获取。

数据库备份、所有 Worker 状态、终端数据库和部署配置保存于 `/home/SATA/WanglabAI/backups/repair-0.8.0-20261005-070020`；使用原数据卷，无新增数据格式迁移；版本说明文件未修改。

清理结果保存在发布目录 `cleanup.json`：旧依赖目录及本批打包目录约 3.97 GB（硬链接实际释放量以文件系统为准），Docker 构建缓存释放 596.2 MB。未启动预览端口，部署后公网 `/api/version` 与主端口相符，WebUI 与四个 Worker 均健康。

## 回退后源码复核（image_tool_execution，2026-10-05，未部署）

本节是生产回退 0.7.3 后继续修复的源码记录，不覆盖上方旧部署记录；没有修改版本文件、启动额外服务或调用付费模型。

- [x] **历史首次打开不再等待重复初始化**：`ui-workspace/navigation.ts` 对明确非空的嵌入历史直接 `openSession`／`history.follow`；仅空白新会话调用 `session.create`。复用原生先发送历史快照、再异步 promote Agent 的机制，避免历史显示等待 Agent 构建。导航 82 项回归通过，包含 create 永不返回时持久历史仍就绪。
- [x] **分支重新接回宿主导航**：`ui-chat/apply.ts` 恢复嵌入宿主 `chat-forked` 通知，标题由后端生成；防重复点击、切会话后的迟到跳转及只读操作，失败写入来源输入框。后端原子分支、精确前缀、模型继承与独立 Chat／AgentSession 保持，分支持久化改在线程中执行以免阻塞事件循环。分支 UI／门控 19 项、原生分支／命令／模型选择 54 项、隔离后端 fork／history 43 项通过。
- [x] **消息编辑异步竞态**：图片读取结束及编辑响应到达均核对 session 与 basePath；离开原对话后不提交旧编辑、不应用旧 rebind。3 项定向测试通过。
- [x] **输入区上下文与左侧刻度**：上下文圆环位于模型选择同一工具栏，百分比、用量和压缩入口收回其弹窗；保留原确认与进度组件。单轮对话也显示左侧刻度。InputBar／ContextMeter／TurnNavigator 116 项定向测试通过。
- [x] **加载失败及时显示**：`DshSurface.svelte` 在 session ready 握手前收到初始化失败也立即退出加载并记录实际错误，不再只等待超时。宿主工具测试 22 项通过，Chat／DshSurface Svelte 编译通过。
- [x] **初始化重复调用审计**：新会话本地建立 draft 并复用 iframe；native `import-history` 仅取元数据与工作区，不重新导入全文或创建 Agent。模型目录已有请求内授权缓存、managed 短缓存和按 worker／签名合并；正常 create 完成后 `session.models` 不重复初选。既有初始化／目录定向测试 17 项通过（隔离 runner 1.46 秒，非产品延迟）。重复 metadata 查询尚无实际耗时证据，未增加缓存或改写该路径。
- [ ] **仍需集成验收**：本节未部署；真实浏览器的冷／热历史加载时间、新会话切换、连续分支／编辑、上下文弹窗和历史流首包耗时仍需在获准部署后验证，不能将单元测试耗时作为产品性能改善结果。

## 回退后设置与附件 UI 收拢（image_options_review，2026-10-05，未部署）

本节仅记录回退后源码，线上仍保持 0.7.3；未修改版本说明、未部署。

- [x] **语言与宽度**：`src/lib/i18n/locales/languages.json` 使用 English／简体中文；`Settings/General.svelte` 复用 SegmentedControl 提供标准／较宽／全宽，兼容旧 widescreenMode。`DshSurface.svelte` 与 `DshConversationInspection.svelte` 发送 chatWidth，`ui-settings/embedded-preferences.ts` 写入 CSS 变量，`ConversationRoot.module.css` 已移除嵌入布局固定 920px 对变量的遮蔽。全宽保留 32px 边距，避免窄窗口反比标准更窄。
- [x] **附件默认／悬浮／预览**：实际 DSH `InputBar.module.css` 的附件按钮默认透明、hover 才填充；`ui-attachment/FileCard` 在 hover／focus 时以恢复文本操作替代 metadata，离开恢复类型／大小。点击正文复用同源父窗口的 FileItemModal，原始 File 不重新上传；blob 在关闭／销毁撤销，异步加载后检查会话和 frame，避免跨会话迟到预览。
- [x] **输入展开与字符阈值**：实际 `InputBar.tsx` 保留同一 Lexical editor，仅切换高度；已有选区、Ctrl+A、Shift+Enter 回归。`pastedText.ts` 四档 512／1024／2048／4096、默认 512 已被 General 和 editor consumer 使用，没有修改未使用的旧 Svelte MessageInput。
- [x] **暗色父子桥接核对**：两宿主发送 theme／textScale；`ui-theme/embedded-appearance.ts` 校验同源父窗口并调用现有 ThemeRuntime.setEmbeddedPreference，OLED 映射 dark 并保留独立属性；`ui-theme/index.ts` 实际注册该监听。文本缩放／背景 token 的进一步消费由 image_tool_ui 负责，本节不冒称已完成其检查。
- [x] **附件路径与可见正文**：`dsh_web.py::_commit_native_prompt_files` 保留既有提交和 native FileBlock，Executor 路径写成独立明确标记的文本上下文；`ui-chat/MessageItem.tsx` 仅在紧邻匹配文件名和 path basename 的完整块时移出可见正文。模型仍收到路径；没有新增端点、网络请求或存储映射。旧未标记 Workspace file 文本保留，避免隐藏用户原文。
- [x] **验证范围**：Svelte 三文件编译、Python 编译与 diff 检查通过；附件／主题桥接／InputBar 合计 114 项通过，包含新增点击原文件预览回归；用户消息 15 项通过，覆盖内部标记精确识别和不隐藏旧／混合用户文字。
- [x] **搜索范围独立复核与文档**：复核 session-query-sqlite 的显式 id 交集、目标 stat、范围内删除、绑定更换及首次重开索引失效；首次读取不再信任其他持久化实例的 opaque revision。中英文 README 与配对记录已同步，单包配对检查与 diff 检查通过；75 项定向测试及类型检查结果由主代理执行并报告，本复核未重复运行。 已核对主代理日志：真实 controller search 27 项通过（`/tmp/wanglabai-search-scope-integration.log`），真实 JSONL Loader 路径 1 项通过（`/tmp/wanglabai-search-scope-loader.log`）。
- [x] **最小真实浏览器检查**：复用现有 `vitest.web.config.ts` 与 `composer-tab-geometry.e2e.ts`，显式 `DSH_SNAPSHOT=replay`，Chromium 7 项通过，覆盖宽／窄窗口及 Chat／Trajectory 切换时输入卡几何；临时 harness 自行关闭，没有启动持续预览或调用模型。此检查不覆盖嵌入宿主。
- [ ] **仍需浏览器验收**：CSS hover/focus 像素效果、三档实际宽度、跨 iframe 文件预览与暗色外观尚未在本轮部署环境验收；不把源码检查与单元测试写成已上线。 独立 DSH harness 不含 Svelte 宿主，不能据此宣称跨 iframe 桥接已通过。

## 回退后账单性能与主题真实消费者（image_tool_ui，2026-10-05，未部署）

本节记录 0.7.3 回退后的源码修复；线上仍保持 0.7.3，未修改版本文件、未部署、未启动额外端口，也未写入生产数据。

- [x] **账单轮询与目录请求合并**：活跃轮次的账单未变化时也退避至最长 30 秒，`turn/start`、`turn/end`、`step/end` 立即唤醒；同批事件只唤醒一次，切对话／账号后的迟到结果不发布。假时钟验证 5 分钟无变化的活跃账单最多 14 次请求，步骤结束仍立即取得新金额。模型目录将进行中刷新通知合并为一次后续刷新，保留连接代失效与销毁清理；纯 UI 设置不重拉目录，自定义 provider 设置仍会刷新。
- [x] **账单汇总读取开销收拢**：`Agents.billing_summary()` 只投影运行所需的生成选项和收据字段，避免每次轮询加载完整运行配置及无关 usage 列；保留停止／中断运行、跨 DSH session、编辑后缀／分支、重复 New API receipt、5% 手续费及图片无加价等既有金额语义。没有新增不可靠的结果缓存：`AgentUsage` 可在迟到结算时原地更新且没有可靠的版本列，因此不能用 run 时间或行数判断缓存有效性。该修复缩小单次读取，不宣称把全量聚合变为 O(1)。
- [x] **主题文字缩放接回实际消费者**：嵌入宿主的 `textScale` 变化即使主题不变也会发布；`ThemePresenter` 将缩放应用到实际使用的 `--dsh-content-font-size`，后续主题／字号更新仍保留缩放。
- [x] **主题背景图接回实际消费者**：`backgroundImageUrl` 由嵌入主题样式实际消费，明／暗及 OLED 使用可读性遮罩；嵌入 shell 在有背景图时保持透明，避免实色 frame 遮挡图片。
- [x] **验证**：后端账单与计费生命周期／New API 现有测试共 74 项通过；主题及 layout presenter 测试共 31 项通过；billing polling、model catalog、browser plugin 定向测试共 38 项通过；ui-theme 与 ui-layout 类型检查通过，相关改动 `git diff --check` 通过。
- [ ] **仍需集成验收**：本节未部署；真实浏览器中的账单轮询负载、背景图像素对比度及不同系统字体缩放仍需在获准部署后验证。

后端隔离测试命令（源码和依赖只读、禁网、临时 SQLite；将测试文件替换为获准的定向测试即可）：

```bash
docker run --rm --network none --entrypoint python \
  -v /home/wanglab/member/WanglabAI/backend:/app/backend:ro \
  -v /home/wanglab/member/WanglabAI/.venv/lib/python3.12/site-packages:/testdeps:ro \
  -e DATA_DIR=/tmp/wangh-billing-summary-tests \
  -e ENABLE_DB_MIGRATIONS=false -e OFFLINE_MODE=true \
  -e ENABLE_PERSISTENT_CONFIG=false -e PYTHONPATH=/app/backend \
  wanglabai:0.8.0-20261005-070020 \
  -c 'import sys; sys.path.append("/testdeps"); import pytest; raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", "/app/backend/open_webui/test/unit/test_agent_models.py", "-k", "billing or image_turn_options"]))'
```

## 回退后文件预览收拢（image_tool_ui，2026-10-05，未部署）

- [x] **共用入口证据**：附件、工作区文件及回收站条目均进入 `FileItemModal.svelte`；原生 FilesBody 则进入 `ui-sidebar-documentpreview` 的 `TextPreview`／`LazyPdfBody`。两条入口的权限和资源协议不同，未强行新增跨协议桥。
- [x] **具体窄修**：共用弹窗改为自适应 full modal，纯代码不再显示重复的 Source／Preview 外层标签；Markdown 首次只解析 10,000 字符，沿用 Show all；DOCX 复用既有有界 `convertDocxPreview`，图片改为可撤销 blob URL；PDF 下载／PDF.js load 在切换和销毁时取消，避免旧文件继续占用网络和 worker。
- [x] **复用边界**：原生 PDF 已有 `IntersectionObserver` 按可见页绘制、渲染取消和像素上限；当前协议接收授权后的完整 bytes，没有现成 Range/resource provider，因此没有重复实现第二套 PDF viewer或虚接工作区入口。
- [x] **验证**：FileItemModal、PDFViewer 均通过 Svelte compiler（0 warnings）；既有 DSH office bridge 定向测试 8 项通过；改动 `git diff --check` 通过。
- [ ] **仍需真实验收**：不同尺寸窗口的弹窗像素布局、超大 PDF 首页时间、真实 DOCX 图片释放及 native 工作区／回收站跨入口一致性尚未部署验收。

- [x] **PDF 分页绘制收拢**：共用 `PDFViewer.svelte` 保留原有滚动、页数和缩放控件，只建立轻量全页占位；`IntersectionObserver` 维护可见页及一屏邻页，单任务按视口距离绘制，离屏页释放 canvas backing store；每页限制 16MP，切换、缩放、resize、滚动和销毁会取消过时 PDF.js render。native sidebar 的 LazyPdfBody 仍是另一协议下的既有实现，未复制到 Svelte。
- [x] **PDF 调度验证**：100 页模拟 PDF 通过首次有界绘制、滚动可见页优先、邻页释放、缩放／resize、16MP 上限、切换文件和销毁取消；真实 Chromium headless 文件检查输出 `PASS {initial:2, rendered:12, nearby:4, placeholderHeight:666.65625}`。Svelte 编译 0 warnings，未启动监听端口。
- [x] **PDF 取消后恢复原尺寸回归**：主代理修正 canvas resize 前未撤销旧 rendered 标记的问题；现有 `/tmp/wangh-pdf-viewer-scheduler-check.mjs` 新增 1x 已完成→1.25x 绘制中→reset 1x，以及宽度 800→900 绘制中→800 两个竞态。修复后两者均重新绘制原尺寸；仅在测试内移除标记清理的负对照会失败（预期重绘 4 次、实际 3 次），确认能复现原空白问题。未改版本、未部署。

模式默认值收尾（源码，未部署）：确认内置 Chat／Work 切换后 BFF 会重放市场个人默认值，覆盖原生已恢复的会话内工具选择，与“用于新对话”的设置文案不符。现仅自定义模式显式应用其模板，内置模式保留当前会话选择；新建会话仍应用个人默认值。新增代理层回归在修复前复现两种内置模式覆盖，修复后连同新会话／自定义模式共 18 项定向后端测试通过；没有增加缓存或修改原生模式引擎。

## 回退后历史打开与正文投影复核（image_tool_execution，2026-10-05，未部署）

本节仅修改源码与回归，线上仍保持 0.7.3；未调用付费模型、未新增服务或端口、未写生产卷。

- [x] **历史身份发现竞态**：原生 `SessionManager.resolveTarget` 拒绝尚未进入目录且未驻留的普通 Session id。嵌入历史跳过重复 create 后，现在遇到未知 id 会等待现有目录刷新，再 retain；沿用原生进行中刷新，不添加缓存。回归模拟真实 unknown-session 拒绝条件，并覆盖等待中被新目标与连接代替换。
- [x] **真实 follow 失败不得报 ready**：原生 `reference.ready` 表示打开尝试结束，RPC 拒绝也会 resolve；现检查 `openState === open` 后才向宿主发布成功握手，失败保留原 RPC code/message。没有改变原生 reference 生命周期约定。相关嵌入握手 6 项通过，ui-workspace TypeScript 检查和定向 diff 检查通过；中英文 README 与定向 pairing 检查通过。
- [x] **正文消费链审计**：检查原生 follow 快照／助手流基线、durable settlement、finish、reasoning-only、重连 replacement、缺失起始事件的历史窗口及 ui-chat 组投影。已有定向原生流／Session／真实 assembler／process group 测试 205 项通过；未发现可确认的独立正文丢弃问题，因此未改写该链路。reasoning-only 保留在过程组，不能冒称为最终正文。
- [ ] **原始故障证据限制**：保留的 0.8.0 post-deploy 日志只有 HTTP 状态，没有 RPC 响应正文或 WebSocket follow 帧；HTTP 200 不能证明 RPC 成功，未出现 HTTP follow 记录也不能证明未订阅。原截图的确切事件负载、真实浏览器的完成态／断线重连／分支首次打开仍需部署验收，不将上述源码修复写成截图问题已确认消失。
- [x] **最小 Chromium 业务验证**：复用 `apps/web/tests/scaffold.ts`、真实 HTTP/WebSocket、临时持久化和无模型 fixture；新增 `embedded-history-workflow.e2e.ts` 以同源 parent fixture 承载 iframe。冷历史正文与 ready、真实 fork RPC、`chat-forked`／rebind、子会话重载及 Chat→Work 双向选择通过；选择断言读取实际 `/api/agentPresets/select` RPC envelope，并记录 standalone scaffold 未启用 idle selection 时的 `agent-preset/locked`。根路径 rebind 暴露 `base.href` 的 `//` URL 错误，已在 embed 归一化尾斜杠并用 root 与生产式 `/api/v1/wanglab/dsh/chats/...` 路径回归覆盖。生产 parent/OpenWebUI 编辑及真实 chat 路由未在本夹具中冒称通过；本验证临时服务和 Chromium 均已清理。
- [x] **浏览器证据与配置边界**：原生 fork-mid-turn 浏览器流程 3 项通过，仅既有 aria golden 因新增 Time 控件漂移而 1 项失败，未改该 golden。新增业务流程 1 项通过，日志在 `/tmp/embedded-history-workflow-final.log`；root URL 修复定向 4 项通过。标准 scaffold 在 extraOverlay 后显式覆盖 registry config（`scaffold.ts:575`），因此直接传入生产配置行的尝试会丢弃 `allowIdleSelection`；已保留该失败解释。最终场景读取生产 patch 的开关，并将其用于原生实例，校验拒绝及双向成功；不能据此宣称整个生产 Loader 集成已经运行。生产 entrypoint 的 `--patch /opt/wangh/wanglab.patch.yml` 后只有 host/port/no-open 参数，源码链未发现后续 registry 覆盖。

## 回退后工作区监视成本收拢（image_tool_execution，2026-10-05，未部署）

- [x] **类型优先与有界退避**：稳定文件每轮由 list＋stat 减为 stat；目录间隔 1.5→3→6 秒，变化／失效通知恢复 1.5 秒，复用既有 listing cache 与请求合并。用户文件操作及过滤后的 step/end、turn/end、workspace/changes 唤醒当前 chat/workspace 的观察者，普通流分片不触发；取消释放等待和观察者，实际读取失败不发送 ready。
- [x] **定向验证**：隔离、无网络、只读源码挂载的现有镜像 runner 中，workspace RPC 与 cache 共 83 项通过，覆盖类型／缺失转换、有界退避、变化重置、失效唤醒、取消清理、初始错误、事件过滤和 namespace 隔离；未运行全套测试、部署或付费模型。
- [ ] **明确保留的限制**：空白会话仍等待真实 follow 首快照；无通知外部目录写入的发现预算为最长 6 秒轮询间隔＋至多 1.5 秒旧缓存＋读取耗时。详细调用次数、事件入口和跨层空白快路径限制见 [运行时对照的收拢记录](audits/0.7.0-comparison-runtime.md#本次对照后的源码收拢2026-10-05未部署)。


## 2026-10-07 修复批次（已部署）

发布目录：`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261007-032639`。本批复用生产 V4 数据卷和 Executor，未改变数据格式；版本说明文件保持原哈希。

- [x] **会话加载**：同一会话重复宿主 rebind 共用初始化，最新请求接收完成通知；JSONL 查找、代际发现与编码检查共用有界并发。生产同布局副本的首次查找约 952–992→358–366 ms，仅为后端文件查找指标。
- [x] **宿主响应成本**：控制快照先过滤后复制，模型与模式目录复用已解码的响应；沿用现有请求合并及版本化插件缓存，不叠加第二套缓存。
- [x] **输入区**：复用原布局测量保持单行、统一间距和文件夹边界；Chat／Work 固定占位；移除嵌入模式 `/` 自动弹窗和提示，手动入口保留。
- [x] **侧栏与呈现**：恢复已有终端入口、侧栏拖大缩回；默认工作区隐藏内部路径；表格复用单一滚动层和已有复制／CSV；刻度提示复用共享定位；市场和压缩复用共享图标。
- [x] **上下文与模型**：上下文官方占用和组成估算分别使用原始语义；压缩状态持续展示。历史模型精确 alias 识别与目录加载状态修正；图片仅显示输出价，能力用“高清输出 | 可调尺寸”，自动为 Auto。
- [x] **本次新增要求**：移除市场“你的新对话默认设置”；按 Pi 定义补齐 `claude-sonnet-5-5`；删除已下架型号专用分支，保留生产使用中的模型及通用历史兼容。WebUI 当前无用户内存配额或 Terminal 父 cgroup，明确其不计入用户执行预算。
- [x] **上游复用**：合入 OpenWebUI `6fb68e43c` 的远程图片分块读取和大小校验；现有 DSH／Terminal 版本已匹配 subproject，未重复整体升级。
- [x] **默认子代理**：普通、fork 与未显式指定模型的工作流复用 Flash 默认路由；独立模型/搜索凭据、权限复核、实际模型计费和清理已修，DSH 62 项与后端 55 项通过。
- [x] **最终交付**：完整 DSH 构建成功；WebUI 4,672、Worker 472 个打包文件与本地产物一致。主端口与公网均返回 `0.8.0-20261007-032639`，五个服务健康；部署前两次确认 active runs、jobs 和四个 Worker 均为 0。复用现有数据卷，无数据迁移。

- [x] **P0 回复结束断连**：两处 DSH 轮次预览 `.slice` 改用已有 Unicode 截断函数，104 项及类型/lint通过；BFF仅转义不合法UTF-8，并记录流异常类型，不扩大正常中文消息。真实Starlette文本发送回归包含旧孤立代理项；wire/workspace共115项通过。旧持久记录保持原值，不执行迁移或清理用户对话。
- [x] **搜索注册回退**：从0.7恢复 HostedSearchProvider 注册、签名Run凭据和relay；补独立Flash搜索身份和实际父Run URL，真实Loader组合检查通过。
- [x] **压缩预算回退**：真实Chat/Work预设显式摘要16384、headroom16384、保留近期20000 tokens，复用Pi预算和DSH原生设置。
- [x] **复用与垃圾清理**：完成客户端/后端/工作区/差异清单，见 `audits/2026-10-07-feature-reuse.md`。删除4个无消费者Excel模块、专属依赖和30个陈旧构建文件；旧隔离环境已停止并清理，生产与回退卷不动。
- [x] **手打文件引用**：`fileReferences/list` 接回 session 绑定的 Executor，复用已有文件搜索／目录读取、权限校验和路由恢复；20 条有界候选、断连取消。工作区 89 项通过，实际宿主手打 `@` 候选与点击插入补验通过。
- [x] **宽表断词**：复用 OpenWebUI `break-normal` 语义；320／375px 下英文单词完整、仅表格局部横滚，复制／CSV 行为保留。
- [x] **最终验收范围**：保留之前 23/25 的完整宿主原报告，随后对两项失败及新增修复逐项补验。回复完成后观察 30.095 秒、30 个采样，输入可用、无断线、无目录请求风暴；原最多一次目录读取的过严断言保留失败原文并单独记录重新评估。文件、主题、侧栏拖动及手打引用均有新报告。未宣称重跑全套、Windows Office 或生产模型性能验收。
- [x] **部署后记录**：启动阶段未发现流转发异常、Traceback 或 HTTP 5xx；清理本批隔离容器、临时状态和四个被替换的未发布镜像，保留上一生产版本、0.7.3 和迁移备份。证据在发布目录的 `release.json`、`acceptance/`、`cleanup-final.json`。
