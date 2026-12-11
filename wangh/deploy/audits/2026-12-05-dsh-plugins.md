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
