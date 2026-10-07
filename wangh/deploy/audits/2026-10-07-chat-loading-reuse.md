# 对话加载链路复用与阻塞修正

## 职责与对照

对照 `dc220976f`、当前源码和 `subproject/deepseek-harness`，本轮保留既有加载协议：

| 位置 | 职责 | 本轮决定 |
| --- | --- | --- |
| `src/lib/components/chat/Chat.svelte` | 用户路由、标题、选中文件夹及历史打开入口 | 沿用已有 metadata 打开接口及常驻 Surface |
| `src/lib/components/chat/DshSurface.svelte` | 同源 iframe、generation、重绑定与真实 ready 确认 | 保留消息身份校验，避免额外文档重载 |
| `wangh/dsh/packages/client/ui-workspace/src/client/navigation.ts` | 嵌入目标与官方 Session 生命周期衔接 | 保留 create 与 follow 的重叠，以及首次模型初始化完成后开放输入 |
| `wangh/dsh/packages/api/session-controller/src/client/sessions` | 官方会话 retain/open、分页、single-flight 目录发现 | 沿用官方实现，不新增历史缓存或另一个加载器 |
| `backend/open_webui/routers/dsh_history.py` | 已归属历史会话打开；仅旧历史做一次性导入 | 复用已读取 metadata；导入事件构造移到工作线程 |
| `backend/open_webui/routers/dsh_web.py` | 用户隔离、公开模型/工作区 metadata 与 Remote 代理 | HTML metadata 不占用异步事件循环 |

`dc220976f` 已有 native Surface 接入，因此不能把它等同于完整的旧 Svelte 0.7 UI，也不能将这一局部修复描述成全站快于 0.7。

## 已修正

- native `import-history` 已取过所属用户 metadata，随后 `_resolve_chat_context` 再取同一行。现允许传入这一请求已读取的 metadata，并重新核对 chat id 与 user id；普通调用继续原来的查询和授权逻辑。
- HTML 代理此前在 async handler 直接运行模型目录和工作区数据库读取。现复用原函数，通过 `asyncio.to_thread` 并发获取；无新增跨用户缓存，无跳过授权。
- 首次 legacy 导入的 `history_events` 遍历原先同步占用 async handler，现沿用同一转换器并在线程执行。不会修改原历史，也不改变原生格式迁移或持久化时序。

## 验证与边界

执行 `test_dsh_history.py`、`test_dsh_rpc_transport.py`、`test_chat_metadata.py`：**51 passed，3.22 秒**。覆盖同用户同 route metadata 复用、其他用户/其他 route 拒绝、保留原历史、HTML 压缩和静态资源透传，以及 metadata 读取不在请求事件循环线程。

隔离对照使用 HEAD 原 `_proxy_http` 与修正后的同一函数，8 个并发 HTML 请求、每个请求两处各 25 毫秒的同步 metadata 读，模拟短数据库等待，未连接生产或模型接口：

| 指标 | 修正前 | 修正后 |
| --- | ---: | ---: |
| 8 个请求完成 | 405.84 ms | 32.89 ms |
| 事件循环最长轮询间隔 | 405.91 ms | 7.73 ms |

生成 HTML 完全一致。这只能证明移除了此同步串行阻塞；不能当作用户对话打开的端到端线上耗时。近期生产 access log 缺少足够的导航样本和耗时字段，尚无可靠线上对照。

## 后续日志核查：历史图片与手动压缩

12:22:11.706 UTC 的“IEEE TRO论文写作指导 - (19)”和 12:25:54.729 UTC 的“IEEE TRO论文写作指导 - (18)”均在手动 `/compact` 时失败，并非新建或历史打开等待：执行分别在 565 毫秒和 709 毫秒内结束，持久事件 `context.compaction.failed` 的错误均为 `Attachment reference is invalid.`；同一时间段历史图片读取接口返回 200。

DSH 新版 `AttachmentStore` 会在请求前调用可选的 `imageHostPath`。WangH 旧适配器只覆盖 `readImage`，因此继承的本地实现把 `openwebui:<user>:<file>` 当作 `sha256:<64 hex>` 解析并失败。已在 `wangh/runtime/wanglab-attachments.mjs` 对合法历史引用返回 `undefined`，保留已验证的网关读取；原生 `sha256` 仍委托上游。相关 runtime 契约测试 4/4 通过。该文件需要随 DSH Worker 镜像重新打包。

同一时段 WebUI relay 仅观察到 11 次 `/responses` 且均为 200，没有新的 `stream: true`、400、502 或 524 压缩错误。两次失败 run 均无 usage 行；`agent_run` 36698… 所在会话无活跃 run，失败已正常收束。

file_cleanup 的持续重试是另一条已知数据问题：`agent_session.context_state` 中一条历史 JSON 含孤立 UTF-16 代理，PostgreSQL 在 `context_state ->> 'workspace_root'` 处抛 `Unicode low surrogate must follow a high surrogate`。它发生在后台清理线程，不是上述压缩失败；未对生产数据库做修改。当前异常发生在删除调用之前，保留文件并重试。

## 后续热路径补充

- `_workspace_binding_payload` 判断 draft 是否已变为历史时，现在复用 `Chats.get_chat_owner_id` 的标量存在性查询。原 `get_chat_by_id` 在首发持久化竞态中会解析完整 transcript；新路径保持 `/` 与 `/c/<id>` 的区别，并在无效 JSON 历史哨兵下正确打开已持久化路由。
- `session.models`／`session.create` 的管理员目录读取、首次模型授权、HTTP 目录／历史模型投影及 WebSocket 模型投影，都复用现有同步函数并在线程执行。首次模型选择完成后才 ready 的屏障没有改变；用户权限仍按每个请求／每条模型投影验证，没有增加跨用户授权缓存。
- 已有 1 秒 model catalog 的填充与显式失效共用一个同步锁；锁只保护同步目录工作，不跨任何 `await`，防止并发 metadata／Remote 读取重复填充或失效后重新发布过期目录。DSH 设置协调继续沿用原 signature、单个共享任务、取消屏蔽与失败后重试。

执行 metadata、project folders、model contract、native resources 与 RPC transport 定向检查：**205 passed，3.48 秒**。覆盖同一目录多线程读取仅填充一次、填充与失效顺序、HTTP／WS 模型权限读取不占请求线程，以及真正加入共享协调后的取消／失败传播。既有纯函数文件夹夹具相应改用 metadata 存在性 mock，不再依赖全量读取吞掉数据库缺失异常。

真实冷／热新建、历史导航分阶段耗时由隔离验收 fixture 记录；这里没有把源码中阻塞移除当成已达到完整 0.7 速度，也未发模型请求或创建生产用户。

## 恢复遗漏的导航快路径（221000）

本轮继续恢复已有契约，不把本地新增等待归因于 DSH 底座：

- 空白嵌入会话确认创建和模型初始化后即可展示真实 Session，不再以首份历史快照作为展示屏障。没有伪造 `openState` 或放宽发送检查；历史、真实重连、已知 follow 错误仍遵守原生快照状态。
- 复用后端已经存在的用户目录标识与授权目录版本摘要。它们沿用原 workspace 响应传给同源嵌入目标；仅已就绪目录、相同标识／版本、明确的目标切换复用同一目录。真实掉线、失败重试、缺字段、权限／目录变化仍失效，未新增第二份目录缓存。当前会话的模型投影优先于目录默认模型，等待投影时不抢写上一个会话的模型。
- 历史展示不再等待文件夹文件导入，也未改成后台扫描。发送、终端和经过授权的实际文件访问仍复用幂等 prepare/import；失败、取消、旧 Executor 不支持或绑定竞态不缓存成功。保留原生历史 cwd、原件和导入冲突 receipt。

合并后的 14 个后端文件共 **432 项通过**。空白导航包 431 项、连接／目录定向 573 项及新增范围／模型切换回归通过；这些数量有交叠，不相加。完整 DSH 与 WebUI 构建通过。首次构建的 optional-property 类型错误已经修正，并保留失败日志。

221000 的全量 GUI 曾有 **23 项失败**，完整日志及静态对照保留在该发布目录 `acceptance/full-gui-failure-audit.json`。随后逐项修正移除控件后的旧断言、精确 SVG 快照、缺少真实服务的 PTC 夹具、两项 CSS 规范差异及打包检查的有界超时。225000 重跑又发现一条 tokens 文案旧断言并修正；最终完整 GUI 为 **10,132 passed、1 skipped、0 failed（627 文件）**，记录在 `225000/acceptance/full-gui-final.log`。跳过不计通过，静态对照不替代实际执行。

端到端比较使用同一隔离 fixture、数据库、合成历史、浏览器参数和冻结的 runner；以实际可编辑输入框为主要条件，并单独观察填入后发送按钮状态。只访问 fixture，不发送真实模型请求。完整记录在 `0.8.0-20261007-221000/acceptance/latency`，展示确认提前不单独当作可发送时间或全站加速。


## 225000：历史目录范围与 GUI 修复

221000 的同 fixture 对照确认每次 warm 导航仍有一个模型目录 RPC，不能声称目录复用已闭环。实际 retarget 追踪定位到 `import-history` 的返回工作区缺少既有 `modelDirectoryCacheKey` 和 `modelDirectoryRevision`；HTML 入口有字段，而历史响应优先作为目标传入，导致缓存范围丢失。两条 `_opened_chat` 路径现并行复用现有模型 metadata owner，补齐同一范围，不新增 HTTP 或另一套目录缓存。真实断线、授权范围变化及缺字段仍作废目录。

相关 14 文件的最终后端合并检查 **434 passed**。旧 Executor fallback 不再按不透明 version 跨轮缓存摘要，逐轮分块重新计算 SHA；新 Executor 的稳定元数据缓存及签权、前后 stat 检查保持。四个相关 Node 文件 **33 passed**。

本轮用户界面复用既有组件：统计浮窗略收窄、去掉 TTFT/TPS 括号缩写，已有统计行预留高度；统一公式容器恢复 0.7 的 block/max-content 排布，短公式不出现伪横栏，真超宽公式可滚；自动编号隐藏，显式 tag、源码及 Word/PPT 复制语义保留。账单仅改总费用／用户费用人民币文案；tokens、tok 的术语修改保留所有 key、placeholders 和金额表达式。`VERSION_NOTES.md` 未修改。

两套构建及 overlay replay 通过。225000 镜像实际文件比对：WebUI **4,897**、Worker **881**、复用 Executor gateway **1**，均与冻结源码／构建一致。Worker 首次构建因 Docker registry TLS handshake timeout 失败，原命令重试成功；失败日志保留。根目录第一次 Python 收集缺少 PYTHONPATH，随后使用既有 backend 路径检查通过，首次错误日志同样保留。


浏览器检查边界：初次 `test:web:built -- <filename>` 在当前 Vitest 版本未限制文件，误启动无关 browser suites；这些检查有实际失败，已保留原始 stdout，并按拥有的 PID 退出，未当作全量通过。随后直接 Vitest 仅运行公式文件；公式数量、显示公式及无 KaTeX 错误断言通过，但旧整页 ARIA golden 与已明确恢复的刻度、表格操作、展开输入、时间按钮和附件文案等不一致。仅手工同步这些已审核的精确 UI golden，不批量 refresh、不改变公式 expected。最终结果另行记录；这也不把中断的 browser lane 宣称全部通过。


225000 最终单文件公式构建回放 **1 passed**；末尾页面错误、警告与 fixture inventory 断言均实际执行通过。原失败与中断记录保留，不改公式 expected，不报告整个 browser lane 通过。

同一 fixture 的最终主验收 **9/9 passed**，公开模型、历史 marker、常驻 iframe、实际可编辑输入均保持；模型目录 RPC 总数 **12→4**，7 次 warm 切换均由 **1→0**。原 203800 runner、身份、合成历史及顺序保持，证据在 `225000/acceptance/latency`。辅助首次 clear 在 warm-new-2 超时，截图仍有完整合成草稿；原失败未定位且保留。未经改动的同 SHA 辅助重试 **9/9 passed**，不发送；额外有界诊断的 4 次 `.fill('')`／真实 Ctrl+A+Backspace 清空均通过，250ms 后 DOM 与 Lexical 内容仍为空，无额外 retarget。不能据此抹去首次失败或认定其根因，不增加猜测性的编辑器恢复状态。

已按即刻更新授权部署 **0.8.0-20261007-225000**。WebUI 与四个 Worker 镜像/health 校验通过，主端口 3001 和 public API 的 build_hash/deployment_id 一致。保持 203800 Executor 与兼容活动用户容器；无发布级 DB 迁移、恢复或历史重写。正式备份、uploads、工作区原件与原生卷保留。生产验证记录在 `production-verification.json`。

## 233652：文件夹切换范围与预览长标题

文件夹切换仍有重复目录加载的原因是四条 workspace PUT 成功响应漏掉既有 `modelDirectoryCacheKey`／`modelDirectoryRevision`。真实 retarget 收到缺字段的绑定后按原契约作废目录；不是 PUT 在等待旧文件导入。现将 GET 已有组装逻辑提取为 `_embedded_workspace_binding`，GET、history-open 和四条 PUT 分支统一复用。保留授权、native cwd、绑定锁、初始化与发送准备屏障、后台 archive 语义；未新增缓存、loader 或设置。

文件预览复用 `FileItemModal`，仅补齐标题栏可收缩宽度、名称省略与完整名称提示、间距及关闭按钮不收缩。未更换 PDF／Office／Markdown renderer，也未改变文件名或下载。

相关后端 **188 passed**、前端 **37 passed**；20 个 Chromium 长标题几何用例覆盖 320／375／768／1440px、中英文及无空格名称，横向溢出为 0，关闭按钮可点击。组件编译无新增警告，WebUI 构建与实际镜像 **4,897** 文件比对通过。

同一组装验收仅执行 cold blank → Folder A → Folder B，没有重复整套导航检查。两次 warm 切换可编辑耗时分别 **221.6／205.1ms**，Send 可用观察值 **238.1／220.0ms**，workspace PUT 为 **35.9／26.2ms**；两次目录 RPC 均为 **0**。scope 有效且同用户 key／revision 不变，原 iframe／document／window／src、chat／path、草稿和模型保留；native session／root 确实随文件夹更新，准备期间仍保持 inert 门禁。两次 warm 未观察到外层整页加载遮罩或 iframe 隐藏。零 page／console errors、零提示词发送和付费模型请求，最后实际清空并确认空草稿 Send disabled。约 205–222ms 包括选择、绑定与 native 初始化，不能宣称零加载或全站超过 0.7。RAF／Send 观测为上界，cold 为新浏览器上下文而非服务／磁盘冷启动。

已部署 **0.8.0-20261007-233652**，仅替换 WebUI。四个 225000 Worker 的 container ID、image 与 health 均未改变，Executor 保持 203800；主端口与 public API 版本一致，五个服务健康。无数据迁移、恢复或历史重写，`VERSION_NOTES.md` 未修改。证据在 `233652/acceptance/folder/summary.json`、`production-verification.json` 与 `build-source-integrity.json`。仅本次隔离 namespace 的容器、网络、匿名卷和私有状态已清理，最终凭据扫描通过；未使用 global prune，未触碰生产 DB、uploads、工作区原件或正式备份。
