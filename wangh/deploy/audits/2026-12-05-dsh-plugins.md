# 2026-12-05 DSH alpha.2 插件适配

发布：`0.10.2-hotfix.37`。复用 `subproject/plugin` 中的插件与现有
OpenWebUI、DSH、OpenTerminal 入口，更新 WebUI、四个 Worker 和 Executor 镜像。
发布等待对话生成与后台任务结束，浏览用户可以在线。

| 插件 | 本次结果 |
| --- | --- |
| Context 0.90.1 | 接入当前会话的详情、历史和附件；复用原生右侧栏，附件缓存按会话隔离。 |
| Better Sidebar | 复用 alpha.2 已有的标签、会话布局和常驻面板，不重复挂载另一套侧栏。 |
| Browser | 接入当前对话的 Executor；支持页面资源、导航与 WebSocket，网页不能读取宿主 DOM 和存储。 |
| Rewind 0.26.0 | 从消息行回退对话并恢复提问草稿，工作区文件保持当前内容；修正新建对话后输入框只读。 |
| Notification 0.1.4 | 复用现有通知设置与提示组件，插件桥接和服务端完成事件合并为一次通知。 |
| Univer Sheets 1.6.2 | 在工作区原文件上编辑 XLSX 单元格和公式。保存合并 AI 对其他单元格的修改，并保留原有图片、图表和关系。 |
| ONLYOFFICE Docs 社区版 9.2.1 | 从同一文件栏打开 DOCX、PPTX，网页和 AI 使用同一路径。文档服务通过签名的文件地址取源，保存回当前账号的原文件。 |

修正浏览器服务默认关闭造成的 404，以及未指定 WebSocket 子协议时发送空请求头
造成的 400。新建对话只读来自 Rewind 在会话重绑后再次保留旧会话；移除额外保留
与延时重试，沿用主视图的实际绑定。图书馆一项测试误把并行读页的启动顺序作为
固定要求，改为核对续跑没有产生额外读页，实际读页和缓存规则保持不变。

验证包括 DSH 完整构建 10 项、相关后端 108 项、前端 54 项、图书馆发布门禁
1008 项通过与 1 项跳过、Worker/Executor 镜像启动，以及真实 Chromium 中的
消息行回退、继续发送、工作区文件保留与通知去重。最终浏览器和发布结果保存于
`/home/wanglab/.cache/wanglabai/builds/0.10.2-hotfix.37/`。

隔离环境用真实 Word 文档和带 6 个媒体文件的 8 页演示稿验证了编辑、保存、重开及从原路径下载。Word 的表格颜色和演示稿媒体在测试文件中保留。跨版本的旧保存会报告冲突，保留工作区中 AI 的最新改动。表格验收包括修改单元格、公式重算及合并 AI 在另一单元格的改动。旧版 DOC、PPT 以及需要 LibreOffice 转换的预览继续使用原渲染器。

## 0.10.3 加载优化与验收方案

| 用户入口 | 已有实现与本轮改动 | 验收 |
| --- | --- | --- |
| 展开侧栏后打开账户菜单 | 沿用 UserMenu 的菜单触发器，让点击区铺满账户行。返回最新使用对话列表底部已有的箭头。 | 在长账户名、拖宽侧栏、移动抽屉及深浅色下点击行尾；返回最新后检查对话列表位置。 |
| 笔记、书架、课题组 | 参考 Zotero 的 libraryView.onSelectionChange 和 Readest 的 useLibrary。首次打开笔记只取其导航数据。保留个人时间线已取的页范围，收到实际变更才刷新，切换筛选回第一页。 | 加载两页 60 条，进入笔记并返回，验证条数和请求数。换组、选收藏、再次点击当前书架分别验收。 |
| 阅读器下载译文 | 承接原有渲染任务的产物键和服务端 current_translation 配对，复用后台已有导出。 | 并发两份导出，将另一份排在首位，只下载本次请求的单语或双语文件；失败后可以重新发起。 |
| 导读、课题组分析、公众号清理 | 复用导读的 Markdown 章节解析，每进程读取静态正文一次。个人要求、词汇、语言、论文和付费对象继续在单次请求中绑定。命中识别缓存时跳过额外内容摘要计算。 | 交替用户和语言后核对输入。导读逐页组装冷/热中位数为 195.3/17.4 µs，课题组为 82.8/1.3 µs，清理为 16.4/0.02 µs。模型耗时与文件解析另行计量。 |
| 会话与个人 Executor | 保留 Terminals 的现有路由锁、HTTP 连接池与用户范围。同一路由的并发请求共享活动探测；失效后共享一次重新发现。授权查询移入线程以释放异步事件循环。 | 模拟八个并发请求及任务取消。失效时观察到一次探测、一次路由发现；路由在途更新时可直接采用新值。 |
| Browser、Files、Notification | 参考 dsh-browser 的 NativeViewPage 恢复已回收的标签。文件树沿用 Better Sidebar、OpenMausBot 和本仓 InlineEditor 对输入法 Enter 的处理。完成通知沿用插件的手动关闭偏好和宿主去重。 | 明确的会话失效可重新打开同一对话的 Browser。验证 403 和其他 404。中文候选确认后保留编辑框，普通 Enter 提交一次。交换两路通知的到达次序。 |
| 上下文与子代理 | 复用团队图及原消息刻度，按团队和节点变化更新头像、名称、颜色映射。刻度预览与实际阅读轮次分别驱动视觉与辅助功能。 | 在原对话悬停、聚焦、展开团队、查看成员及跳到消息；预览时保持正文当前轮的 aria-current。 |
| 应用、删除、下载 | 沿用实际动作的现有入口。打开、选择、下载直接响应。现有删除、恢复等确认复用 Modal 与 ConfirmDialog，关闭子层保留父层焦点和滚动状态。移除无调用的私有辅助代码。 | Chromium 验证顶层和 iframe 的取消、Escape、组件卸载，再关闭父层；服务端渲染可完成。 |

### 会话引擎与上下文

DSH 继续管理网页对话、子代理、工具、工作区、取消与上下文压缩。OpenTerminal 的 agents 路由已支持进程生命周期、按账号和会话隔离及请求幂等。Codex app-server 提供 thread/start、resume、compact/start 与 turn/interrupt；Claude Code 提供 stream-json、resume 与审批；OpenCode 的 ACP 及 session/compaction 也有独立会话状态。把一个 CLI 作为全部模型的分发器会同时维护两份历史、审批和取消状态。当前生产 Executor 使用 DSH，候选的 CLI 能力应按实际安装的可执行文件展示。

若开放原生 CLI，由用户为一个会话选择一种引擎，复用现有 OpenTerminal adapter。上线前走一次发起、确认、取消、恢复、压缩后继续和重连，并按提供方请求 ID 将用量与 New API 收据对应。未安装的引擎显示不可用。现有 DSH 手动和自动压缩沿用同一持久化流程，记录一次 checkpoint，保留后续所需工具调用与结果配对。

### 构建、容量与后续测量

1. 从当前源码构建 DSH、OpenTerminal、OCR 与前端依赖，Worker、Executor 与 WebUI 可共享 BuildKit 的依赖层。冻结的 SheetJS 包可从现有 pnpm 内容存储播种；同一构建的安装与 deploy 共用缓存。保留已打开网页需要的按内容命名的资源。
2. 用独立 PostgreSQL、候选镜像和模拟提供方验收，不挂生产数据。比较本轮前端构建产物及后端源码与候选镜像，实际打开 3001 所用的 WebUI→Worker→Executor 入口。记录镜像烟测、浏览器和图书馆发布门禁结果。
3. 按生产 Compose 同时切换 WebUI 和四个 Worker，Executor 走现有创建与空闲刷新流程。以真实健康检查、版本和旧有页面资源验证部署。清理本轮临时产物、已无容器引用的过期产品镜像，保留当前版及上一版。
4. 后续用同一组论文、相同缓存状态测图谱入队、等候 GPU0、推理、检索、前端绘制及 Office 首次打开各阶段的分位数。GPU 利用率快照、提示词微基准或单个组件测试均不能代替生产端到端耗时。队列扩容以每用户及每课题组的等待和显存实测为依据。

复用来源包括 `subproject/zotero/chrome/content/zotero/elements/libraryView.js`、`subproject/readest/apps/readest-app/src/hooks/useLibrary.ts`、`subproject/plugin/dsh-browser/src/client/electron/NativeViewPage.ts`、`subproject/plugin/DSH-better-sidebar/src/client/ime-guard.ts`、`subproject/plugin/dsh-notification/src/client/index.ts`、`subproject/OpenMausBot/src/components/SidebarThreadRow.ime.test.ts`、`subproject/codex/codex-rs/app-server` 和 `subproject/opencode/packages/core/src/session/compaction.ts`。

### 3001 上线结果

12 月 5 日 21:02（北京时间）已发布 `0.10.3-hotfix.2`。三次空闲采样及切换前复核均满足条件。WebUI 和四个 Worker 全部健康；新建个人 Executor 使用本轮镜像。生产抽查分别取回一份旧页面资源和一份新资源，均返回 200。启动期间一个内部健康探测短暂返回三次 503，下一次返回 200，观察窗口内未发现用户入口返回 5xx。

| 验收项 | 结果 |
| --- | --- |
| 图书馆发布门禁 | 五项通过。后端 1008 项通过，1 项跳过。候选前端产物对比 4863 个文件，后端对比 500 个文件，均一致。 |
| 插件与工作区 | 候选浏览器六步通过。另测文件上传、引用、预览、原件下载、终端主题和分栏拖动。实际 Worker 验证 97 个包、108 个文件及 9 个异步块。 |
| 通知 | 同一常驻 iframe 连续更换三次对话。两种事件顺序及两种提醒时长均正确，关闭后迟到事件未重建提醒，后台对话仍遵守手动关闭设置。 |
| 发布与清理 | 保留线上及回滚镜像，删除 23 个无容器引用的旧产品或中间镜像、精确选取的旧构建缓存、临时构建和测试副本。清理前后文件系统可用空间净增 10,773,082,112 字节。 |

验收、服务状态和清理记录位于 `~/.cache/wanglabai/builds/0.10.3-hotfix.2/`。图谱 GPU 吞吐与真实付费模型响应时间尚待生产负载采样。

## 2026-12-09 上游适配

| 来源 | 本轮集成 |
| --- | --- |
| OpenWebUI 0.14.0 | 回移 `ENAMETOOLONG` 时重新读取上传内容并缩短存储键的处理，保留附件显示名和下载名。 [上游上传入口](https://github.com/open-webui/open-webui/blob/v0.14.0/backend/open_webui/routers/files.py) |
| Open Terminal 0.19.0 | 从源码构建 Terminal 更新，保留现有用户范围内的执行器与 Browser 路径。两处宿主代理回归覆盖请求定长转发、断线后的安全读重试、写请求单次送达、压缩下载和 Range。 [上游 Terminal 0.19.0](https://github.com/open-webui/open-terminal/tree/v0.19.0) |
| DSH 0.2.3-alpha.4 | 合并原生工具注册、会话持久化和侧栏树导航。保留 Work 计划、历史文件和助手文本编辑，嵌入界面沿用现有 Rewind、Context 与通知入口。 [上游 Alpha 4](https://github.com/deepseek-ai/deepseek-harness/tree/da0d9842537f4ce472691d53ad9467eaa5a0b0a8) |
| Univer Sheets 1.6.3、ONLYOFFICE Docs | XLSX 沿用同一文件栏的单元格编辑及原位条件保存。DOCX 和 PPTX 沿用原生编辑器。保存状态查询遇到短时网络错误或 503 可恢复，关闭等待失败时保留草稿。 [Univer 1.6.3](https://github.com/dream-num/univer/releases/tag/v1.6.3) |

网页版核对当前 WebUI 与 Worker 配置实际挂载的入口。Tauri 插件、Electron 原生 Browser 视图和 Univer Office 的独立浮窗均属于各自的桌面或额外插件组合，本轮网页版验收范围为现有会话右栏内的 Browser 和工作区编辑器。

源码专项已通过 DSH 会话、Plan Mode、Tools 与 PTC 共 1,867 项，Host 子代理 796 项，右侧栏、文件与文档预览 1,636 项，以及 Executor 运行时 66 项。Terminal 与代理专项 232 项，长文件名与附件后端专项 102 项，WebUI 前端专项 28 项。WebUI 全量 `npm run check` 仍报 219 个既有错误及 17 个警告。完整构建与候选镜像上的真实浏览器验收单独记录。

DSH Web 构建的 Chromium 与 WebKit 回归通过真实工作区菜单和会话行核对了滚动、窗口缩窄和浮层关闭。当前 WebKit 缺少 CSS anchor positioning，共享组件复用 `useAnchoredPosition`。原生 CSS 探针仍反映该引擎的能力缺失。Chromium 另通过 XLSX 原位保存验收，关闭标签等待条件上传，原文件的 B3 由保存后的工作表 XML 核实。

## 0.11.0 插件接入与 Office 验收

候选接入 DSH `0.3.0-rc.1`。以下 15 项对应 `subproject/plugin/` 中的来源。上游版本列记录本次核对的检出，实际挂载和内置资源见各行。

| 上游来源 | 0.11.0 实际接入与验收范围 |
| --- | --- |
| `DSH-better-sidebar` v0.34.0 | 会话右栏使用本地 Files、标签、文件预览和 Terminal；保留各自的会话绑定及标签持久化。核对现有入口与布局，未移植上游额外的 Git 图和侧栏状态。 |
| `ai-app-lab` `03a3246` | 个人投资助手沿用已内置的 `88c983d` 证据政策和证据比对脚本。市场入口启动当前工作区会话；上游独立投资应用本轮未接入。 |
| `awesome-claude-video-skills` `74d782d` | 当前视频制作技能引用已内置的 `b6e11b5` 目录，共 532 项。视频渲染沿用 Framewright、Chromium 和 ffmpeg；本轮未验收新目录或新外部生成服务。 |
| `drama-skills` v0.14.1 | 短剧继续使用本地 0.11.2 十二阶段及已回移的 0.12.1 字幕时间与镜头识别。保留现有工程文件格式、工作区和市场入口。本轮未验收 0.14.1 工作流。 |
| `dsh-browser` 1.2.2，`4874e9d8` | WebUI 会话右栏连接用户自己的 Executor，沿用隔离代理、页面资源与 WebSocket。上游 Electron 原生视图属于桌面组合，本轮未纳入网页版 UI。 |
| `dsh-context` v0.94.1 | 本地包版本 0.92.0。定向移植 rc.1 投影缓存和投影句柄、桌面文件能力发现、面板直接 Skill 用量与部分显示修复。保留当前会话的鉴权、冷读、历史和附件路径。上游新增 Prompts 浏览器、跨会话 Fleet/补算及余额展示未整包迁入。 |
| `dsh-message-copy-enhance` v0.2.1 | Markdown 复制逻辑已复用到原生消息动作，经现有入口处理代码、数学和表格。构建继续保留 MIT 许可证。 |
| `dsh-message-rail` `c937c48` | 轮次跳转沿用本地 TurnNavigator，复用正文阅读位置和子代理导航。网页版未独立挂载上游的轨道状态。 |
| `dsh-notification` v0.1.4 | 主配置挂载本地通知包，沿用会话投影、宿主提示、手动关闭设置和事件去重。上轮验证过迟到事件与常驻 iframe 切换；本轮浏览器未单独补测系统通知。 |
| `dsh-rewind` v0.28.0 | 本地包更新至 0.28.0。用户消息动作复用官方插槽和本地化翻译，排在原生撤回之后；侧会话和直接子代理不显示该动作，移动端保持显式点击聚焦。Web 仍用本地会话授权、消息 ID 预览与提交契约；上游文件快照监听未移植。 |
| `dsh-smart-charts` `0595787` | 当前内置 8.4.1 技能取自该提交，沿用用户主动发起的市场入口和现有产物预览。未叠加独立图表插件界面。 |
| `dsh-tauri-plugins` `72f86ec` | 上游提供桌面右键菜单与会话插件。WebUI 使用自己的原生网页菜单与会话生命周期，未挂载 Tauri。 |
| `dsh-univer-office` `d77e284` | 复用 Univer Sheets 编辑器的核心挂载和本地 Files 条件保存，XLSX 并行读取文件和加载编辑器。旧 XLS、CSV、TSV 使用各自的只读路径。独立浮窗与插件级文件存储不进入 WebUI。 |
| `dsh-web` v0.4.24 | 上游独立 Web 产品与任务板未挂载。会话、模型、任务和工作区由已配置的 WebUI 与 DSH Worker 提供。 |
| `laborany` v0.6.0 | 复用已内置的 `e05f394` 财报分析方法、同行比较和比率计算，入口为个人投资助手。未接入独立应用或新服务。 |

Context 的 Host 组合测试在实际会话和投影注册器上验证七个路由注册、卸载清理及有界历史读取，并移除了旧 `sessionProjectionCache` 测试桩。Rewind 契约测试覆盖按消息 ID 预览和提交、会话首部已变更时返回 409、无效模式及已被隐藏的目标。两插件与文档相关测试合计 10 个文件、121 项通过。Office 全包测试为独立覆盖口径，包含 73 个文件、838 项通过，其中有正式打包后的按需依赖与许可证检查。

| 补充验收 | 结果 |
| --- | --- |
| 会话插件和 Files | Context、Rewind、Notification、Browser、Files 与轮次导航共 50 个文件、588 项通过。Host 的 Browser、兼容协议和工作区文件鉴权通过 77 项。 |
| 消息复制与渲染 | Markdown、TeX 和剪贴板动作共 4 个文件、31 项通过。更广的 DSH UI 回归中有 3043 项通过，另有 6 项 Markdown DOM 快照不一致，涉及仅有表头的表格、宽表与引用、数学边界三组内容的流式和完成状态。该回归与专项套件有重叠。 |
| Executor 内置工作流 | 视频制作通过 4 项，包含真实 MP4 渲染和音频补齐。投资助手通过证据比对、转载去重、缺失及零分母比率、HTML 表格和 PDF 生成。短剧本地 7 份自检脚本均通过，其中 6 份共报告 54 项。 |
| Smart Charts | 隔离 Executor 运行上游套件，243 项中通过 241 项，图表执行与渲染均通过。其余两项要求上游的 frontmatter 字段和依赖兼容区间，当前内置包沿用 WanglabAI 的显式调用配置与精确依赖版本。 |

### Office 取舍与复测

| 路径 | 隔离证据与发布取舍 |
| --- | --- |
| DOCX、PPTX 首次和再次打开 | 固定 0.10.3-build.8 WebUI、真实 Files 和本机 HTTPS，交替测试 ONLYOFFICE `9.2.1-fonts.6` 与 `9.2.1-fonts.7`。通过样本的首开中位数分别为 Word 1.824/2.036 秒、PPT 2.382/2.471 秒；复开分别为 Word 1.130/1.213 秒、PPT 1.268/1.367 秒。0.11.0 沿用 `.6` 的原生加载路径，Office 发布变更集中在 XLSX。 |
| 字体 WASM 与现有预热 | `.7` 在原生 iframe 中将 WASM 请求提前约 0.9 秒，未缩短编辑器就绪时间。重复记录包括缓存命中和重试，实测每次最多一次有字节的网络传输。早期 33 秒样本伴随 `require.js` 的 `ERR_NETWORK_CHANGED` 和初始化异常，稳定复测未出现该尾部。现有 Files 在成功列出 DOCX/PPTX 时启动 Docs 原生缓存预热；观察到预热先完成时，`.6` 真实首次点击至就绪为 Word 1.53 秒、PPT 2.08 秒。 |
| DOCX、PPTX 原件保存 | 候选 Executor 的新版 multipart 解析器丢弃 `filename*`，两个格式的初次保存均被拒绝。回调改用普通 `filename` 后，Office 后端 79 项回归通过。使用重建的 WebUI `974b4db75bb7` 与 ONLYOFFICE `.6`，两份中文文件名的原件均从 Files 打开并编辑正文，保存产生新版本，下载 XML 有新文本，重开读到该版本。原生品牌和关于入口均隐藏。Word 首开与重开用时 1.766 与 1.199 秒，PPT 用时 1.987 与 1.336 秒。PPT 保留 8 张幻灯片与 6 份媒体的原始 SHA-256，编辑器重新编号了 ZIP 内的媒体路径。 |
| XLSX 文件读取和编辑器加载 | 文件授权读取与解析、生效渲染器加载可以重叠。把工作簿显示格式化移回现有解析 Worker 后，共享脚本由 3,000,396 字节降至 3,267 字节。新打包的 XLSX 入口、解析和 Univer 依赖合计约 3.47 MB gzip，旧合包约 4.15 MB gzip。打包依赖与 source map 已核对，主程序和 XLSX 不依赖 FortuneSheet 的主线程渲染模块。 |
| XLSX 原件保存与外部文件变更 | 旧版隔离夹具基线的首开与重开用时 2.505 与 0.852 秒。重建的 0.11.0-build.1 镜像在 Files 验收中首开 1.604 秒，保存后重开 0.924 秒。首开请求了 Univer，未请求 FortuneSheet。下载原件的 ETag 和工作表 XML 确认保存生效，外部更改和编辑中的草稿均得到保留，并验证手动刷新读回外部版本。将首个文件响应暂缓 1 秒复测，Univer 请求早于浏览器收到文件约 0.95 秒。 |

验收证据位于 `~/.cache/wanglabai/builds/office-0.11.0.W1munv/`，包括 `candidate-fixture-images-rebuilt.json`、`native-rebuilt-final/office-word-ppt-save-readback.json`、`xlsx-rebuilt/excel-current-image.json`、`xlsx-rebuilt-overlap/excel-current-image.json`、`office-multipart-tests.log`、`plugin-matrix-*.log`、`office-stable-comparison.json` 和 `excel-chunk-audit.json`。
