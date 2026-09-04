# 更新日志

## [0.6.0-rc.31] - 2026.09.05

RC.31 聚焦模型配置、Files 预览、拓展目录和历史会话加载。模型运行依赖
`@earendil-works/pi-ai` 从 `0.82.1` 升级到 `0.84.2`，并以官方 DSH
`dsh-v0.1.3-alpha.1`（`d347e703908d0406b7a7ef80e3a0e594d86b2215`）作为本轮选择性迁移
基线。管理员 Connection 以原始模型 ID 为路由身份，独立保存显示名、上下文窗口、最大输出
token、DSH catalog provider 与连接级协议；OpenAI Chat Completions、Responses 和 Anthropic
Messages 使用各自模型列表协议，兼容网关的增强 `models` map 也可直接导入。Gemini 继续使用
独立 `google-generative-ai` 格式，不经 OpenAI 形状猜测或二次转换。

Files 仍是 DSH 原生可拖动 Details 列，新增从文件预览返回目录的明确入口，并为 PDF、PPTX、
DOCX 全屏预览提供可见的退出动作。Workspace 目录响应继续由服务端派生并限制在当前会话 cwd，
同时返回预览所需的实际内容类型。对话费用的“实时更新”仅在当前会话仍生成时出现；生成结束
后后台结算轮询不再把已经完成的回复显示为进行中。

历史会话列表删除逐条 `locate`、文件 `stat` 与冷日志读取，直接消费持久层 header 和
`sessionListMetadata` 投影，缺少投影的会话保持可见，因此会话数量增长不再线性增加首页磁盘
访问。Extensions 的 Tool/Skill 目录只在首次展开时并发读取；Chat 隐藏安装型 Skill，Work
保留完整目录，Ask user 使用双语名称、说明和问号图标，MCP Tool 使用结构化名称。Command
移除外置的 Model、Permission、Feedback，常用命令补齐中英文说明，并与 Skill 共用名称排序
实现，减少重复代码。

### Verification

- DSH GUI 完整测试 `290 files / 4105 passed / 1 skipped`，模型、Files、Extensions、费用、
  Command、历史列表和 OpenWebUI 后端聚焦测试均通过。
- DSH production build、OpenWebUI production build、三类候选镜像及 `9900` 浏览器验收通过。
- 发布仅更新现有 `wanglabai-rc13` 开发栈并继续复用原 PostgreSQL、Redis、Workspace 和
  状态卷；不访问生产数据，不修改 New API 管理面。

## [0.6.0-rc.30] - 2026.09.05

RC.30 聚焦 Files、Extensions、附件上传反馈和历史会话初始化四条高频交互链路。
Files 继续使用 DSH 原生 Details 列，不增加悬浮层或第二套 Workspace：默认宽度收窄到
`420px`，用户可通过现有全高分隔条在 `320–1280px` 间连续拖动，列宽直接参与主网格计算并
压缩、重排对话内容；对话列保留 `420px` 下限，使文件预览可以获得更多实际工作宽度。
Session Header 的 Files 与 Terminal 操作组恢复到距右侧 `28px`，不再保留无对应控件的
`60px` 空白。

Extensions 入口只显示一个“拓展 / Extensions”名称，不再重复 Chat、Work 或 Custom 模式。
真实 DSH Session 可用后即并行预取原生 `tool.list` 与 `skill.list`，首次打开只展示驻留目录，
不再临时触发两次网络等待。Chat 与 Work 都能选择实际安装的文档 Skill；Work 继续额外提供
用户询问、后台任务、子代理、工作流及其他真实 Tool。菜单不生成仓库中没有安装的能力，
所有可见拓展初始关闭，内部 `exit_plan_mode` 则保持可用且不暴露为用户拓展开关。

桌面文件继续通过浏览器 multipart 二进制上传到服务端派生的当前工作区，而不是把桌面路径
交给 Agent。上传 RPC 现在返回每个文件的实际工作区路径；草稿插入结构化文件引用后，界面
同步提示复制数量和目标目录。历史会话的 Command 目录改为每 Session 单飞，请求期间发生的
任意次数失效只合并为一次尾随刷新，消除同一会话初始化时约七个并发 `commands/list` 请求。

### Verification

- 相关布局、Extensions、上传和 Command 目录测试 `155/155` 通过；完整 DSH GUI 测试
  `289 files / 4101 passed / 1 skipped`，DSH typecheck 与 `git diff --check` 通过。
- DSH Web production build 成功；五个关键浏览器文件 `22/22` 通过。完整 Web 回归中
  `78` 个文件通过、`1` 个跳过；唯一旧断言改为显式选择 `web_fetch` 与 `web_search` 后，
  真实 CLI 文件复测 `4` 个通过、`8` 个按环境跳过。
- 发布仅替换唯一 `wanglabai-rc13` 开发栈在 `9900` 使用的三类候选镜像，继续复用既有
  PostgreSQL、Redis、Workspace 与 DSH 状态卷；不操作生产环境或 New API 管理面。

## [0.6.0-rc.29] - 2026.09.04

RC.29 收敛 DSH 嵌入界面的重复控制面。Command 菜单不再列出已经由 WanglabAI
composer 外置管理的 Feedback、Model 与 Permission；模型只保留输入区的原生选择器，
当前会话权限只保留输入区控件，Settings 中的权限行仍仅设置未来会话默认值。Extensions
隐藏内部 `exit_plan_mode`，批量启用或关闭拓展时也不会改动该内部工具。

Files 工具区改为可响应宽度的文件树与 viewer/editor：宽屏左右分栏，窄屏自动堆叠，
右侧 Details 拖动边界保持可见。PDF、PPTX、DOCX、图片、HTML、Markdown、代码与文本
沿用同一文件选择状态；UTF-8 文本支持编辑、保存、取消、未保存和错误状态、`Ctrl/Cmd+S`
及 Tab 缩进。保存调用新增的 chat-scoped Workspace 写入 RPC，经现有 OpenTerminal executor
和确定性 Terminal id 写入服务端派生 cwd；路径继续受 Workspace 根目录限制，Project 文件
写入后更新既有存储台账。本次没有新增文件后端、容器、数据库、Volume 或重型编辑器依赖。

### Verification

- DSH typecheck、完整 GUI 测试 `289 files / 4100 passed / 1 skipped`、client package gate、
  相关 README 与翻译配对门禁通过；DSH 与 OpenWebUI production build 均成功。
- Workspace RPC 后端测试 `21/21` 通过，相关前端聚焦测试 `123/123` 通过，
  `git diff --check` 通过。
- DSH Web E2E 构建成功，但本机缺少 Playwright Chromium，浏览器套件未完成；旧 CLI
  快照另有默认 Web 工具目录差异，本次未通过改写快照隐藏该差异。
- 发布只更新唯一 `wanglabai-rc13` 开发栈的应用镜像并继续复用既有 PostgreSQL、Redis、
  Workspace 与状态卷；不访问生产数据或 New API 管理面。

## [0.6.0-rc.28] - 2026.09.04

RC.28 收口 resident DSH 首屏与草稿会话的关键路径。嵌入页优先激活 Host 已注入的
Session 与 cwd，完整 `session.list` 改为后台校准；Workspace、模型或历史会话热重绑定时
仍执行 authoritative 列表刷新。新对话不再因已有会话规模等待数秒，也不创建额外 Harness、
OpenWebUI 记录或用户 executor。

首条 Prompt 的草稿落库通知移入 DSH 原生接受边界，删除 HTML 注入的 `fetch` 包装；接受后
沿用同一个 Session 和草稿 id，不再触发多余 rebind。React 应用只在子组件监听器完成挂载后
报告 ready，Host 在此之前发出的 Files/Terminal 打开意图会排队一次。Workspace picker 打开
期间 composer 不再抢走新文件夹名称的焦点，关闭后恢复正常输入焦点。Worker 健康检查改用
常量开销的 `host.describe`，不再扫描全部会话。

### Verification

- 受影响 DSH client tests `10 files / 234 tests`、Workspace/InputBar focused tests
  `3 files / 112 tests` 通过，DSH client TypeScript build 与 `git diff --check` 通过。
- 临时 worker 候选已在唯一 `wanglabai-rc13` 开发栈完成完整 Cypress：`13/13` 通过，覆盖
  首轮发送与 OpenWebUI 标题、Workspace/Terminal、上传与 PTY 释放、Search、多协议模型、
  resident New Chat、历史重绑定、原地模型切换和 reasoning 默认值。
- 发布继续复用原 PostgreSQL、Redis、Workspace 与四个 worker 状态卷；不接触生产容器、
  生产数据或 New API 管理面。

## [0.6.0-rc.27] - 2026.09.04

RC.27 将 LiveAgent 的共享前台运行时准备方式与 OpenCode 的有界预取方式收敛到现有
resident DSH surface：当前对话就绪后仅准备一个浏览器草稿，New Chat 直接消费已经完成的
Workspace 与原生 Session 绑定，不再在点击路径等待模型目录同步、`session.create` 和初始
模型选择。预热不创建 OpenWebUI 对话行，首条 Prompt 仍是侧栏记录的唯一创建点。

预热草稿只在模型、Workspace 和 Folder 完全一致时消费；从 Folder 入口创建对话不会误用
无 Workspace 的绑定。iframe、DSH Worker、插件图和用户 executor 均不因 New Chat 重建。
Chat 固定提供 Shell 与文件基础能力，Search、Fetch、Code 可选且默认关闭；Work 在相同核心
能力上默认启用 Search、Fetch、Code。两种模式的安装型 Skill 均默认关闭，选择状态继续由
DSH 原生 Session 持有，不增加 WangH 侧的重复目录或选择 RPC。

Connection 现在统一拥有请求协议，管理员模型只配置原始模型 ID、显示名、上下文长度与 DSH
catalog provider；模型切换不再重写接口格式。文件面板、Terminal 和 Workspace 操作仍指向
同一个服务端派生 cwd，Files/Terminal 入口保持在外层导航栏并驱动 resident DSH 面板。

### Verification

- OpenWebUI 草稿/重绑定测试 `17/17`、后端模型/协议/Workspace 测试 `115/115`、DSH
  能力与文件面板聚焦测试 `109/109` 通过。
- DSH GUI 完整测试 `289 files / 4096 passed / 1 skipped`，DSH typecheck 与 production build、
  OpenWebUI production build 及 `git diff --check` 通过。
- 根目录 `svelte-check` 仍有与本次修改无关的既有诊断；本次修改文件未增加诊断。

## [0.6.0-rc.26] - 2026.09.04

RC.26 将 `time-context` 的 UI 过滤收敛到 DSH runtime 的单一判定，兼容短名与命名空间
插件 id，避免同一轮对话重复显示 Runtime environment；时间快照仍保留在 DSH 模型上下文。
模型目录快照在新对话和模型切换之间保持 30 秒，并继续支持管理员显式刷新。认证首屏仅在
首次配置响应未包含用户字段时再次读取配置；执行器首次路由解析复用既有 Terminal route，
只有失效重试才刷新，减少重复发现和切换延迟。

### Verification

- DSH runtime context `12/12`、对话 UI `75/75`、轨迹 UI `30/30`、OpenWebUI API `2/2` 通过。
- DSH client build、OpenWebUI production build、后端聚焦测试 `25/25`、Python `compileall`
  与 `git diff --check` 通过。
- 仅更新现有 `wanglabai-rc13` 开发栈；继续复用原 PostgreSQL、Redis、Workspace 和状态卷，
  不接触生产容器、生产数据或 New API 管理面。

## [0.6.0-rc.25] - 2026.09.04

RC.25 收敛两条会让对话中断的原生链路。`time-context` 在多个 preset/listener
同时准备同一 DSH step 时共享注入门控，并兼容短名与完整包名；同一 turn/step 只会
进入一次时间快照，旧日志中的时间节点也不再渲染成可见的 Runtime environment 行。
时间信息仍保留在 DSH 会话中供模型使用。

搜索路由在模型专属 provider 无法声明路由、不可用或返回 provider/格式错误时，改用
已配置的中立 provider；取消和明确的协议冲突仍原样返回。这样 DeepSeek、GPT、Claude、
Gemini 与 Grok 使用各自原生请求格式时，不会因某个专属搜索适配器的空响应让整轮对话
变成空白，也不会改写 New API 的响应、usage、价格或模型身份。

### Verification

- OpenWebUI focused tests `8 files / 42 tests` 通过，生产前端构建通过。
- DSH 定向回归 `7 files / 250 tests`、time-context `20/20`、Web 路由 `24/24` 通过。
- DSH host/client/web 构建、Cordis catalog/tool catalog 一致性、Python `compileall` 与
  `git diff --check` 通过。
- 只更新 RC13 开发栈的 WebUI、四个 DSH Worker 和惰性 Executor；复用现有数据库、
  Redis、Workspace 与状态卷，不接触生产容器、生产数据或 New API 管理面。

## [0.6.0-rc.24] - 2026.09.04

RC.24 修复一次会直接阻断 Workspace、Files 与 Terminal 的前端字段错配：Host
返回的 `workspaceRoot` 现在由 DSH surface 正确写入 resident 会话，文件夹切换后不再
丢失 cwd 或进入无响应状态。OpenWebUI 请求错误统一归一化为可渲染字符串，Provider 返回
字符串、Error、FastAPI/OpenAI 错误 envelope 时都不会再触发二次异常或整页空白；模型目录
请求增加短 TTL single-flight，快速打开新对话时合并重复请求。

### Verification

- Frontend focused tests `34/34` 通过。
- `npm run build` 通过；Python `compileall` 与 `git diff --check` 通过。
- 只更新 RC13 开发栈的 WebUI、四个 DSH Worker 和惰性 Executor；复用原有数据库、
  Redis、Workspace 与状态卷，未触碰生产容器、生产数据或 New API 管理面。

## [0.6.0-rc.23] - 2026.09.04

RC.23 修复两个会直接阻断对话的生命周期与展示问题。正常 DSH 轮次结束后保留 1 秒
原生队列窗口，迟到的下一轮 prompt 继续使用同一 Provider，避免 cleanup 竞态造成
`NO_ADAPTER` 和页面空白；错误与取消仍立即收敛。轨迹布局在最终折叠层过滤内部
`time-context` 快照，时间信息继续保留在 DSH 日志和模型上下文中，但不再重复显示为
“Runtime environment”步骤。

### Verification

- WangH harness focused tests `30/30` 通过。
- DSH Trajectory/UI focused tests `29/29` 通过。
- Python 编译与 `git diff --check` 通过。
- 只更新 RC13 开发栈的 WebUI、四个 DSH Worker 和惰性 Executor；复用原有数据库、
  Redis、Workspace 与状态卷，未访问生产容器、生产数据或 New API 管理面。

## [0.6.0-rc.22] - 2026.09.04

RC.22 修复常驻 DSH 会话快速提交下一轮消息时的 Provider 生命周期错误。当前轮仍在
收尾时进入原生 Queue 的消息继续由同一 AgentRun 观察；执行器会逐轮跟随队列，直到
最后一轮完成后才释放 `wanglab-run-*` 模型适配器。工具返回后的下一次模型调用不再因
Provider 被提前清理而报 `NO_ADAPTER`，多轮对话也不会停在无响应状态。

### Verification

- AgentRun、DSH 路由与模型契约测试 `148/148` 通过。
- RC13 浏览器回归将覆盖连续消息、Workspace、文件上传、Terminal、沙箱与搜索。
- 发布只更新 RC13 WebUI、四个 DSH Worker 和惰性 Executor 镜像，不重建数据库或
  Redis，不访问生产数据和 New API 管理面。

## [0.6.0-rc.21] - 2026.09.03

RC.21 修复 DSH 轨迹面板把内部 `time-context` 快照误显示为重复步骤的问题。
时间快照仍保留在 DSH 持久日志中供模型使用，但不再生成用户可见的轨迹行；默认
preset 的采样间隔调整为 24 小时，避免长工具链反复追加相同的上下文。修复覆盖
Trajectory 回放测试，并继续复用 RC13 的唯一开发数据库、Redis、Workspace 和四个
常驻 Worker 状态卷。

### Verification

- DSH focused tests `213/213` 通过，后端搜索/relay tests `17/17` 通过。
- RC13 真实浏览器复现：Workspace/Terminal、文件上传、沙箱边界、模式切换和
  DeepSeek `web_search` 全部通过；搜索完成约 5.4 秒。
- 生产容器、生产数据和 New API 管理面未访问或修改。

## [0.6.0-rc.20] - 2026.09.03

RC.20 修复 RC19 候选中联网搜索与拓展多选的阻断问题，并把已完成的对话、Workspace、
上传和运行时节点修复打入同一个不可变候选镜像。发布继续复用 `wanglabai-rc13:9900`
的唯一开发数据库、Redis、Workspace 与 Worker 状态卷。

### Changed

- `web_search` 的多查询并发按查询隔离失败：部分 provider 查询失败时保留并合并成功
  结果，只有全部查询失败才返回首个错误；调用方取消仍立即取消整个批次。
- Wanglab MCP 搜索把协议有效但没有来源的响应作为空结果处理，不再伪造
  `WEB_PROVIDER_ERROR`，也不因单个空查询丢弃同批的有效来源。
- Extensions 单项开关提交后保持菜单打开并就地刷新选中状态，避免用户每选择一项都
  重开目录；Chat 与 Work 仍只显示 DSH 原生目录中实际安装且允许选择的能力。
- `time-context` 继续供模型获得当前时间，但内部 Runtime environment 节点不再重复显示；
  对话完成、Workspace 快速重绑定与通用文件上传沿用 RC19 已修复的 resident 链路。
- Workspace 候选验收同时覆盖已有 Workspace 列表和合法空状态，不再把没有用户项目的
  新账号误报为页面失败。

### Verification

- DSH 搜索与 Wanglab provider 聚焦回归 `85/85`，Extensions 聚焦回归 `16/16`；
  真实 Web composition 搜索回放 `6/6`，覆盖一条失败查询与一条成功查询的同批执行。
- DSH production build 与 `git diff --check` 通过。
- 候选镜像、RC13 健康状态与浏览器验收记录在本次部署完成后更新。

## [0.6.0-rc.19] - 2026.09.03

RC.19 收口嵌入式 WangH 的新对话、Workspace、能力目录和标题所有权。选择 Workspace
或子空间时仍停留在 / 的 New Chat Hero；首条 Prompt 被 Host 接受后才创建一条
OpenWebUI 对话记录。模型切换只重定向 resident DSH Session，不重载 iframe、Harness 或
Worker；Files 与 Terminal 继续使用同一服务端派生 cwd。

### Changed

- resident DSH 重绑定在 workspace 请求完成前以目标 key 保持 pending 状态；异步
  `wangh:workspace-bound` 不再重复发起同一 rebind。Session 的 A -> B -> A 快速切换只提交
  最终 A，不创建过期 B、不为 B 请求历史，也不重复加载 A 的历史窗口。
- 同一路径内 Workspace/Folder 切换产生新的 DSH Session id 时，现在会重连会话事件流，
  并在连接完成后执行一次 `session.list` 同步权威运行态。旧 Session 不再吞掉新 Session
  的 `running:false`，避免回复已完成但界面永久停留在 Deep diving 或整页空白。
- 草稿 Hero 在 Chat 尚未物化时使用 Host 注入的临时 Session 显示 Extensions；RPC 在调用时
  解析当前目标，Workspace 或模型切换无需重新挂载 conversation surface。
- OpenWebUI 标题任务可读取 Chat Completions 与 Responses API 的结构化内容；裸文本和纯数字
  占位符不会写入侧栏，失败时也不复制用户首句或调用 DSH 标题兜底。
- OpenTerminal 锁定上游升级到 `0.12.3` / `c0273cc3`，保留 WangH 多租户执行、文件与进程
  取消 overlay，并通过源码指纹和离线重放验证。
- Workspace picker 使用 OpenWebUI 原生 Workspace 根目录和子文件夹，根目录按钮与嵌套子空间
  不再同时显示选中；选择操作不会进入空对话，也不会提前创建侧栏记录。
- 嵌入式 DSH Worker 禁用首轮 LLM 标题插件，避免暂时显示数字或重复请求；OpenWebUI 原生
  title task 是唯一标题来源，只有有效 provider 输出才替换 New Chat，并投影回 resident
  DSH 文档。
- 拓展菜单改为按需读取当前 Session 的原生 `tool.list` 与 `skill.list`。Shell、文件
  发现/读取、图片读取与 Skill loader 是隐藏基础能力；Chat 只展示默认关闭的 Search、
  Fetch 和 Code，Work 再展示默认关闭的文档 Skill、后台任务、子代理、工作流与用户
  询问。选择通过原生 `tool.select`/`skill.select` 记录与执行，不再显示合成能力。
- Chat 与 Work 使用 DSH 原生 time-context 接收浏览器时区；联网搜索只走模型中立的
  `wanglab-mcp`，网页抓取独立走 DSH HTTP provider。已删除 hosted 二次模型搜索的路由
  claims，GPT、Claude、Gemini、Grok 与 DeepSeek 不再先进入错误的模型专属搜索链路。
- 文件面板、拖拽上传、目录浏览和 Terminal 保持在同一 Workspace cwd；同一 cwd 的 PTY
  跨 Agent Run 复用，Workspace 根目录改变才建立新的 DSH Session，仍复用热 Worker。
- Composer 的回形针、粘贴与整页拖放现在共用一条文件入口。PNG/JPEG/WebP/GIF 保留为
  DSH 原生图片附件，PDF、DOCX、PPTX、Markdown、代码及其他文件上传到当前会话目录并
  插入文件引用；上传完成前禁止发送，右侧 Files 与 Composer 使用同一 Workspace 路径。
- `time-context` 快照在 Agent step 间复用五分钟，仍向模型提供当前日期和时区，但其内部
  Runtime environment 节点不再作为普通对话步骤重复展示。
- Workspace 和模式切换沿用同一个浏览器文档与缓存目录；连续切换取消过期 rebind 请求，
  不触发全局连接重建或重复目录加载。
- 异步拓展目录加载完成后由 `ResizeObserver` 重新定位菜单，选项增加时仍完整向上展开；
  Chat 不再弹出 Ask question。侧栏删除了两个重复且不属于用户主路径的 Models 入口，
  管理员模型配置与聊天模型选择器保持不变。
- 中英文产品文案统一使用 Workspace、Chat、Work、Extensions 和完整的
  Quick Development/Enterprise Suite 描述；模型输入模态文案提供双语值。

### Verification

- P0 后端聚焦回归 `44/44`，覆盖标题输入、reasoning 清理、搜索组合和协议契约；
  OpenWebUI 前端回归 `6 files / 38 tests`，Python 模块编译通过。
- DSH Session/runtime、Extensions、菜单、Web tool 与 preset 聚焦回归
  `7 files / 255 tests`；DSH 类型检查和完整 production build 通过。
- DSH GUI 完整回归 `289 files / 4087 tests`，Web 浏览器 replay 完整回归
  `79 files / 262 tests`；问答、Plan、Goal 和 Subagent 场景显式开启各自可选拓展，避免
  测试夹具将默认关闭误判为运行卡死。
- OpenWebUI production build、三套上游 overlay 指纹检查、Agent Note 格式与分类检查、
  本次修改的两组翻译配对及 `git diff --check` 通过。
- 复用现有 wanglabai-rc13 Compose 项目、数据库、Redis、Workspace 和四个 Worker 状态
  卷；本 RC 不创建或重置数据库，不接触生产 3001 或 New API 存储。

## [0.6.0-rc.18] - 2026.09.01

RC.18 将工作区文件、持久终端和 DSH 会话继续收敛到同一条服务端绑定链路，修复跨轮次
终端路由仍携带首轮 AgentRun 的问题。上传、拖拽、目录浏览和文件预览均使用当前会话
派生的 workspace root；模型切换仍只更新 DSH Session route，不重建 Harness。

### Changed

- 持久 PTY capability 明确标记为 `persistent_terminal`，同一用户、DSH session 和
  workspace cwd 可以跨 AgentRun 复用；普通 process 仍严格绑定单次 run，跨 session 或
  cwd 的请求继续被拒绝。
- Workspace Files 的选择上传、拖拽上传、目录创建、面包屑、代码/Markdown/PDF/PPTX/
  图片预览继续走 Host workspace API，上传成功后刷新当前目录并写入文件引用。
- DSH `tool-skill` 只发布可见 Skill 的摘要目录，正文仅在模型调用 `skill` 或用户显式
  `/skill` 时加载；WangH 不再强制注入 `time-context`。
- 统计信息保持单行：本轮 `Cost`、Conversation 累计费用、turn/step、耗时、TTFT、
  吞吐、Cache hit 和 tokens 统一使用 New API/DSH 权威返回；消息详细指标只在悬浮或
  聚焦时展开。
- New Chat 复用同一个 DSH iframe，只重连 chat-scoped 事件传输并直接绑定目标 Session；
  热切换不再执行 `session.list`、`workspace.list`、旧历史/子代理同步或全局
  `connection/reset`。空草稿直接打开空会话窗口，不请求 history/subagent 目录。
- 嵌入式模型切换不再把当前 Session 的选择写成 DSH 共享默认模型，因此不会触发
  settings 更新和模型/preset/command/skill 目录级联刷新；独立 DSH 保持原有默认行为。
- 容器化 DSH Worker 显式使用原生 `--no-open`，WangH patch 同步保留
  `webStartup.openBrowser`，不再在四个常驻 Worker 启动时执行无效的桌面浏览器交接。
- 版本和 RC13 部署配置统一升级到 `0.6.0-rc.18`，沿用原有 `wanglabai-rc13` 数据库、
  Redis、workspace 和四个 DSH worker 状态卷，不创建新的开发数据库或备份。

### Verification

- DSH GUI 完整回归 `4035 passed, 1 skipped`；聚焦 UI 回归 `77 passed`，前端工具测试
  `25 passed`。
- Project folder/workspace RPC `27 passed`；后端 terminal/workspace `85 passed`；executor
  PTY `8 passed`；Skill composition `4 passed`。
- DSH runtime `379 passed`；热绑定、模型与后端 draft 定向回归分别为 `75 passed`、
  `14 passed`、`75 passed`；DSH Host/Client typecheck、DSH 完整构建和 OpenWebUI
  production build 通过。
- `9900` 实栈协议测试中，热 New Chat 的 DSH HTML、Workspace 与 Session 创建分别为
  `29 ms`、`14 ms`、`76 ms`，模型切换为 `25 ms`；四个 Worker 与 WebUI 均为 healthy。
- `git diff --check` 通过。全仓 `npm run check` 仍被既有类型检查基线阻塞（`88` 个文件中
  `363 errors, 6 warnings`），本版本不宣称该项通过。

## [0.6.0-rc.17] - 2026.09.01

RC.17 修复工作区上传后模型无法引用文件的问题，并把 Chat、Work 的内置能力重新交给
DSH 原生 preset 一次性装配。新对话继续复用常驻 Harness 与已经解析的管理员模型目录，
切换模型只更新当前 Session route，不重建 iframe、插件图或 Worker。

### Changed

- Files 以 Host 返回的当前目录为唯一上传目标，不再使用可能过期的 DSH `cwd`；支持
  文件选择和拖拽多文件上传，成功后立即刷新目录，并把工作区相对路径作为 DSH 文件
  引用插入输入框。无项目对话使用 `.wangh/chats/<opaque-id>`，项目对话继续使用
  `.projects/<project-id>`
- Chat 与 Work 切换不再重复执行 `tool.list`、`tool.select`；内置模式由 DSH preset
  应用一次默认能力，Custom 模式才叠加用户保存的 Skill/Tool 选择。Chat 提供 Web 与
  code 能力组，Terminal 和基础文件能力保持内置；Work 增加任务、子代理、工作流与
  全部已安装 Skill
- 内置 PDF 与 Word Skill 随 DSH Worker 发布，executor 补齐 PDF、OCR 与 DOCX 运行依赖；
  Skill 面板直接读取 DSH 原生 Skill/Tool 目录，不维护第二份虚假能力清单
- 每轮 New API 权威费用按 DSH turn 保存，并显示在对应助手回复的运行指标旁为
  `Cost ¥...`；输入区底部只显示 `Conversation ¥...`。对话中切换模型不会改写历史轮次
  的费用，浏览器不进行本地价格估算
- 保存的 reasoning effort 若不属于当前精确模型声明的档位，选择模型前改用该模型的
  DSH `defaultEffort`；不按模型名称猜测档位，也不发送 `default` 或其他伪值
- 新对话与重复打开模型选择器复用同一份已解析管理员目录；只有 cache key、管理员
  catalog revision 或 client boot revision 变化时才重新解析，模型名称、分组、简介、
  输入输出模态与自身头像继续以 OpenWebUI 管理员配置为准
- 搜索保持 provider-neutral `wanglab-mcp`，网页抓取保持 DSH HTTP fetch；MCP 搜索预算
  保持 55 秒，时间上下文仍由 DSH 原生按需能力决定，不由 WangH 全局注入。
  DeepSeek hosted search 继续禁用

### Verification

- 后端模型与搜索 `67 passed`，费用 `8 passed`，模式语义 `9 passed`，workspace、模型、
  搜索组合 `118 passed`
- DSH 定向集成 `124 passed`，Workspace 面板 `22 passed`，嵌入式上传引用 `1 passed`，
  上传链路 `36 passed`，会话/项目隔离 `26 passed`，费用与模型 `109 passed`
- DSH GUI 完整回归 `4032 passed, 1 skipped`（`289` 个测试文件通过）；OpenWebUI 与
  DSH production build、聚焦 oxlint、Agent Note 格式、翻译配对和 `git diff --check`
  通过

## [0.6.0-rc.16] - 2026.08.31

RC.16 把无工作区对话、项目工作区、Files 与 Terminal 收敛到同一条会话路径，并补齐
浏览器文件上传；同时修正管理员模型目录与 DSH 原生能力目录之间的重复路由选择，
避免把不受支持的 reasoning effort 发送给实际模型。嵌入式 Harness 继续常驻，新对话、
对话切换和模型切换不再因相同 iframe URL 重复加载前端。

### Changed

- 管理员配置的 WangH route 优先于 DSH 内置的同名模型目录；reasoning effort 只从
  精确模型声明的档位中选择，不再按模型名推断、改写或补充不支持的默认值
- 模型目录缓存保留当前模型的名称、分组、简介与自身头像；当前模型头像优先加载，
  后台目录刷新时不再用默认标识覆盖已经显示的模型元数据
- 未选择工作区的草稿和正式对话使用稳定的 `.wangh/chats/<opaque-id>` 私有目录；选择
  项目后仍使用 `.projects/<project-id>`，DSH cwd、Files 与 Terminal 始终指向同一根目录
- Files 折叠层新增多文件上传入口，上传复用现有 Terminal multipart 网关并携带当前
  DSH Session；文件进入当前打开目录后立即刷新。对话私有目录不计项目配额，项目目录
  继续沿用既有配额账本
- Chat 固定提供持久 Shell、Files、代码、Web 搜索与抓取，额外 Skill 默认关闭；Work
  增加计划、目标、后台任务、委派、待办与工作流，并默认启用全部已安装 Skill；切换
  Chat、Work 或 Custom 后重新读取当前会话的 Skill 状态
- 新对话与模型选择热路径复用稳定目录数组、集合查找和单一 Fuse 索引；搜索输入不再
  重算完整模型签名，键盘滚动限定在当前弹层，模型/元数据刷新不再重建 Harness iframe
- 费用在独立的不截断行显示本轮与整段对话累计金额，运行时间、TTFT 与吞吐量在回复
  完成后保持可见；金额仍只读取 New API 返回的权威结算数据
- MCP 搜索等待边界调整为 55 秒，避免客户端 25 秒先于正常上游搜索流程终止

### Verification

- 后端完整单元测试 `430 passed`；DSH Web 完整回归 `262 passed, 15 skipped`
  （`79` 个测试文件通过，`1` 个跳过）
- DSH workspace、Skill、模型与费用组件定向回归 `69 passed`；OpenWebUI 模型目录
  定向回归 `1 passed`；宿主 steering E2E `6 passed`
- OpenWebUI production build 与 DSH 完整 build 通过；文档翻译配对 `988/988`，
  `git diff --check` 通过
- 原地更新既有 `wanglabai-rc13` 测试栈与 `127.0.0.1:9900`，不创建或替换数据库、
  Redis、工作区和状态卷，不操作生产 `3001` 或 New API 数据

## [0.6.0-rc.15] - 2026.08.28

RC.15 收敛新对话、模型切换和嵌入式 DSH 的生命周期：`/` 与 `/c/:id` 共享一个常驻
Chat/iframe，路由变化只重绑定服务端会话，不重新下载前端、重建插件图或启动新的 DSH
进程。空白草稿在浏览器首次打开时只保留短期内存上下文，首条消息通过准入后才创建
OpenWebUI Chat、DSH Session 与工作区记录。

### Product Contract

- OpenWebUI 负责认证、管理员模型目录、Chat 记录、左侧列表和唯一标题任务；DSH 负责
  原生对话、协议 adapter、reasoning、工具循环和可视化；Terminal 只承载按需 PTY
- `Chat` 与 `Work` 分别映射 DSH `minimal`、`standard`，用户可从任一内置模式创建并
  命名 Custom 模式；Skill 入口只调整该模式或对话允许的 Skill/Tool 组合
- 新对话默认不选择项目；首条消息前可选择已有项目或创建项目。Files、Shell、工具与
  底部 Terminal 始终读取同一个服务端派生 cwd，不接受浏览器提交任意目录
- 模型切换只调用当前会话的 `session.selectModel`。reasoning 依次采用用户对精确模型
  的上次选择、DSH profile 显式默认、精确模型声明的最低非 `off` 档位，不按名称猜测
  或创建 `default` 伪档位
- 模型列表只投影当前用户可访问的 OpenWebUI 管理员模型；第一管理员标签决定分组，
  名称、简介、输入输出模态和头像保留模型自身配置，不借用默认 W/G 标志

### Performance And Lifecycle

- 将唯一 Chat 组件提升到应用布局，使 New Chat 与已保存对话之间切换保留同一 DSH
  iframe；新增同源 rebind 消息与立即重连，避免重新执行静态资源、目录和插件初始化
- 模型目录增加用户级版本缓存、60 秒热读取和并发 single-flight；首次读取后，新对话
  与重复打开选择器直接展示缓存，再由宿主目录保持权限和 revision 权威
- 浏览器 draft 不再因为 workspace GET 写入 AgentSession 或 Workspace；废弃标签页由
  有界 TTL 清理，首条 prompt 仍在 Run 准入之后原子物化并可完整回滚
- 模型选择事件同步回 OpenWebUI 的当前模型状态，但不会触发 iframe URL 重建；语言
  变化才重新装载静态文档，聊天变化使用重绑定
- Terminal Dock 折叠时保持 PTY 和 xterm 挂载，按工作区复用；全用户最多四个 UI PTY，
  超出时淘汰最久未使用工作区，显式关闭才释放对应 lease

### Tools, Workspace And Compatibility

- 删除 DeepSeek hosted-search 辅助模型、搜索专用 Responses/Messages relay 与协议猜测；
  DeepSeek 主模型使用官方 DSH OpenAI Chat Completions 配置
- Chat 与 Work 都注册 provider-neutral `web_search` 和 `web_fetch`；DSH/pi-ai 按 OpenAI
  Chat、OpenAI Responses、Anthropic Messages 与 Gemini `v1beta` 原生编码工具调用
- 搜索 provider 固定为 `wanglab-mcp`，抓取 provider 固定为 DSH HTTP；单步最多四个
  查询，搜索和抓取分别有明确的 60 秒边界
- 工作区选择器显示“当前对话”默认项、可搜索项目和按需创建表单；右侧 Files 与底部
  Terminal 使用同一实时 binding，切换项目不要求重载整个 Harness
- 保留 OpenWebUI 原生标题生成且仅在首条 prompt 成功入队后调度一次；失败不复制用户
  首句，也不调用 DSH `session.refreshTitle`
- 费用行继续读取 New API 权威结算，显示本轮与多轮对话累计金额；生成中保持轮询，
  不依据 token 数在浏览器猜测价格

### Cleanup

- 删除 hosted search 的模型解析、payload 改写、路由与测试矩阵，以及未使用的运行时
  搜索配置和旧环境变量
- 恢复 DSH 原生 agent-preset UI，继续禁用重复的模型管理、插件库存、独立 workspace
  管理和 DSH 标题生成入口
- RC.15 原地升级 `wanglabai-rc13` 测试栈的 WebUI 和四个 DSH worker，继续使用
  `127.0.0.1:9900` 与已恢复的 PostgreSQL、Redis、工作区及状态卷；不新建空数据库，
  不修改生产镜像或数据卷；发布后移除 RC.12 运行栈、旧预览网络与未使用的测试数据盘

### Verification

- Agent、模型、搜索、标题、计费、Workspace 与 Terminal 后端定向回归
  `185 passed`；OpenWebUI 前端定向测试 `24 passed`；DSH 完整 GUI 回归
  `4011 passed, 1 skipped`
- OpenWebUI 与 DSH production build、`git diff --check` 和 DSH overlay 离线重放通过；
  overlay SHA-256 为
  `467aa892dbbb75004f21a5a2988636509cf5c556901e8892e3944ddf2a2ccd7e`
- 最终不可变镜像 `wanglabai:0.6.0-rc.15-20260828-025604` 已部署到
  `127.0.0.1:9900`；Image ID 为
  `sha256:0de76cd62f599ba080b0f198179672218a8ae85b40c3cbb36a2582944687a3fd`，
  OCI version 为 `0.6.0-rc.15`，revision 为
  `1c0eff2d884625fd1ba8437de047b651bc0c08b1-dirty-rc15-1d69228ce75b`；WebUI、
  四个共享热 DSH Worker、原 PostgreSQL 与 Redis 全部健康且重启次数为 `0`
- 最终真实浏览器 E2E `11 passing`、`0 failing`、`0 skipped`，耗时 `3:12`；覆盖空白
  草稿不落库、首条消息前选择和创建项目、模型原位切换、按精确模型记忆 reasoning、
  常驻 iframe 对话重绑定、OpenWebUI 自动标题、Files、真实 PTY Terminal、当前新闻
  搜索，以及 OpenAI Chat、OpenAI Responses、Anthropic Messages 与 Gemini `v1beta`
  四种原生协议
- New API 费用验收等待完整 `65` 秒对账批次边界后读取权威记录，确认本轮与多轮累计
  金额更新；未通过浏览器 token 单价推算，也未额外轮询受限的 New API 日志端点
- RC.13 override 使用独立 `RC13_AGENT_DATA_DIR` 与 cgroup parent，避免 executor
  误入 candidate 数据根；浏览器入口增加项目级 `flock`，同一测试账号不能被并行
  E2E 清理。验收后旧 RC.12 预览资源与测试数据盘已移除；生产镜像与数据卷、RC.15
  数据及唯一正式备份 dump 未修改

## [0.6.0-rc.14] - 2026.08.27

RC.14 重新建立 Chat、Work、Custom 三者的产品边界，并把工作区、reasoning effort 与
New API 计费从临时前端状态收回各自的服务端真值。该版本继续使用四个共享热 DSH
Worker 与按需用户 executor；登录、空白新对话、切换模型和选择模式都不会创建新的
DSH 进程或 Terminal 容器。

### Product Contract

- `Chat` 是原 Minimal composition 的正式产品名，默认提供对话、搜索、网页抓取、文件
  与代码操作、持久 Shell、按需 Skill 和上下文压缩；它不包含计划、目标、后台任务、
  委派和工作流
- `Work` 是完整 WangH Agent 技能包，提供编码、文件、Shell、检索与 Skill，并增加
  计划、目标、任务、委派与工作流；内部 wire id 继续使用 `standard`，不向用户暴露
  旧名称
- 对话能力入口只叫 `Skill` 并使用 DSH 原生 Skill 图标；`Custom` 不是能力入口，而是
  用户以 Chat 或 Work 为基础命名并保存 Skill/Tool 组合的个人模式
- 模式只在首条消息前确定 Harness composition；切换模型只改变精确模型 route 与
  reasoning effort，不重建 iframe、Harness 或工具图
- reasoning effort 首次采用精确管理员模型在 DSH profile 中声明的 `defaultEffort`，
  之后按用户和模型记忆上一次选择；不存在随机档位或名为 `default` 的伪选项
- 新对话默认不绑定项目；用户可以在首条消息前搜索已有项目或展开创建表单。选中后
  Files、模型文件工具和底部 Terminal 使用同一服务端校验 cwd
- OpenWebUI 仍是自动标题的唯一所有者，使用原生任务模型、模板和 provider adapter；
  不复制用户首句，也不调用 DSH `session.refreshTitle` 作为失败兜底

### Changed

- Chat composition 补齐 DSH 原生 Web fetch、持久 PTY/Shell、文件系统与编辑器、Skill
  loader、用户询问和 compaction，同时保持计划、目标、任务、委派与 workflow 未注册
- Custom 模式存入每个用户自己的 `settings.wangh.agent_modes`，可创建、删除、设为默认
  并选择；活跃 Custom 的 Skill/Tool 选择由同一用户设置持久化，不写共享 DSH 数据库
- 工作区选择器改为可搜索的现有项目列表与按需创建表单，支持视口定位、外部点击与
  Escape 关闭；空白页的选择不会提前物化 OpenWebUI Chat
- 本轮与当前多轮对话累计费用直接读取 New API 权威记录；第一步出现前也会显示活动
  Run，并在生成期间持续刷新，不以 token 单价在浏览器内猜测金额
- 模式解析移除重复的用户表读取；设置更新同步当前请求对象，避免同一交互再次查询
  数据库。模型目录和对话启动继续复用宿主预载状态，不因模式或模型变更重挂 DSH
- 删除用户可见的 `Minimal`、`Standard`、`Skills & Tools`、`Capabilities n/n` 与
  `Agent 预设` 等旧文案；内置模式为 Chat/Work，额外能力入口为 Skill，个人组合归入
  Custom modes

### Verification

- OpenWebUI 模型、preset、workspace、reasoning 与 billing 相关回归：`273 passed`
- DSH GUI 完整回归：`3986 passed, 1 skipped`；client typecheck 与 production build
  均通过
- Custom 模式浏览器回放：`6 passed`；Chat composition snapshot 与旧文案审计通过
- 最终不可变镜像 `wanglabai:0.6.0-rc.14-20260827-192842` 已部署到
  `127.0.0.1:9900`；Image ID 为
  `sha256:e0c8795fb21bab45064bfc321adaafef15340c39076ee4709ab578183c641bf4`，OCI
  version 为 `0.6.0-rc.14`，revision 为
  `bb6051d048dfdb79db49cbb6975ae38fdfc4a1c3-dirty-rc14-33260356f4da`；WebUI 与四个
  共享热 DSH Worker 全部健康
- 真实浏览器 E2E `9 passing`：空白对话不落库、Workspace 创建、模型原位切换、
  OpenWebUI 自动标题、右侧 Files、双 PTY Terminal 与显式释放、DeepSeek 搜索均通过；
  Chat Completions、Responses、Anthropic Messages 与 Gemini 四种协议的搜索和标题通过
- `git diff --check` 通过；生产 `3001`、RC.12 `9892` 以及 RC.14 的 PostgreSQL/Redis
  容器在部署前后保持原 ID，测试 Chat、Project、executor、PTY 与录像已清理

## [0.6.0-rc.13] - 2026.08.26

RC.13 把 WanglabHarness 收敛为单一 Work 工作流，并修正标题、工作区、能力选择与模型
切换之间长期交叉的状态所有权。OpenWebUI 继续负责账号、管理员模型目录、Chat 记录和
侧栏和标题生成；DSH 负责原生对话、模型协议、reasoning 与工具循环；用户 executor
只承载按需文件和 PTY，不因登录、打开对话或切换模型而创建或重启。

### Product Contract

- OpenWebUI 原生 `/api/v1/tasks/title/completions` 是唯一自动标题生成入口，直接使用管理员
  配置的任务模型、标题模板和对应 provider adapter，不再读取或回写 DSH 标题元数据
- OpenWebUI `chat.title` 是数据库、浏览器标题和左侧列表的持久真值；正式标题写入后
  使用标准 `chat:title` 事件刷新现有列表，不由前端轮询、复制首句或猜测历史元数据
- 自动标题只可原子替换 `New Chat`、`New Conversation`、`新对话` 或空标题；用户手工
  改名优先，任何迟到的 provider 标题都不能覆盖
- 手工改名和自动标题都只写 OpenWebUI；生成失败不复制用户首句、不调用 DSH
  `session.refreshTitle`，也不增加第二条兜底链路
- 产品只保留一个 Work composition；历史 `minimal` 会话迁移到 `standard`，用户直接
  选择真实安装的 Skills；Files 与 Terminal 使用右上角和底部工具栏的直接图标入口
- 新对话默认不绑定项目，使用用户隔离的 general 工作目录；用户可以在首条消息前
  搜索已有项目或新建项目，选定后 Files、Shell 与 Terminal 共享同一个受控 cwd
- 模型头像只使用管理员模型自身 identity；模型切换仅更新 DSH 会话路由和 reasoning，
  不重建 iframe、plugin graph 或 Harness

### Fixed

- 删除前端 750 ms 标题轮询、首句复制、prompt-prefix 判定、DSH history 投影和相关
  兜底；OpenWebUI 标题完成后通过标准 `chat:title` 事件刷新侧栏
- 工作区选择改为真实项目列表、搜索与创建；未选项目不再创建每对话私有目录，也不把
  通用目录计作项目占用，右侧 Files 和底部 Terminal 读取同一绑定结果
- 删除重复的 Workspace scope 控件和 Minimal/Work 双重配置；Agent 空闲时 Skills 可
  调整，并由 Host 持久化到当前会话
- 模型目录继续只投影 OpenWebUI 管理员可见模型，头像按精确模型 identity 映射；模型
  状态迟到不再触发 DSH surface 重挂载
- 联网只注册 provider-neutral `wanglab-mcp` 检索实现；DSH adapter 继续负责 OpenAI
  Chat/Responses、Anthropic Messages 与 Gemini 协议工具调用，不再同时注册 hosted
  DeepSeek 搜索造成错误路由
- 空白页文案统一为 `Create Future Here / 在这里创造未来`，能力入口只展示真实可用项
- RC.13 候选显式自动配置 `wanglabai-rc13` Terminal policy，Files、Terminal 与工具
  executor 不再因缺失 policy 返回 `503` 或触发共享 DSH Worker 重启
- 工作区搜索、名称与描述草稿提升到 DSH 应用生命周期，启动阶段组件重挂载不会截断
  用户正在输入的项目名称
- executor 子进程显式消费内部就绪失败；工具路由失败仍按调用返回错误，不再形成未处理
  Promise rejection 并退出共享 Worker
- 嵌入页面仅在宿主明确给出不同的 Session id 时进入 settling；普通嵌入测试页不会因
  缺少 WangH 宿主 id 永久禁用 composer，真实 WangH 切换仍等待 workspace 绑定一致
- RC.13 Compose 从隔离数据目录动态解析 XFS quota 设备，不再把一次启动时的 loop
  编号固化到下一次重建；RC.12 的容器、卷、端口和镜像保持独立

### Verification

- DSH 完整 Web 组装与无密钥回放通过：`79 passed, 1 skipped` 个测试文件，
  `262 passed, 15 skipped` 个用例；完整 GUI 回归通过：`3988 passed, 1 skipped`
- OpenWebUI Workspace、模型、reasoning、标题、搜索与运行时相关后端回归通过：
  `193 passed`；标题投影、原生刷新、用户改名和竞态专项复验：`17 passed`
- OpenWebUI WangH、DSH surface 与项目 API 前端单元测试通过：`25 passed`；生产
  `npm run build` 与 `git diff --check` 通过
- DSH 持久 overlay 检查与离线重放通过，SHA-256 为
  `5cdbb4b3fb6ab4fe48999a15008b8db07b7743f5159927952ee2de1e4f31df55`
- `npm run check` 仍报告 OpenWebUI 上游既有的 `368 errors / 6 warnings`；本版本涉及的
  Chat、DSH surface、WangH 工具与 layout 没有新增诊断，ChatItem 的四项诊断可在
  当前 HEAD 原文件复现，生产构建不受影响
- RC.13 最终不可变镜像为 `wanglabai:0.6.0-rc.13-20260826-092225`，Image ID 为
  `sha256:f0bc8657a58ce1f24c53d7c95703e22eb80409e6c2d5047f975a0bffc56b8ef9`；OCI
  version 为 `0.6.0-rc.13`，revision 如实标记为
  `5ee434236c8ca0d4bb1627f20c2694088caab077-dirty-rc13-continuation`
- 独立 `9900` 预览的 WebUI 与四个共享热 DSH Worker 均健康且重启次数为 `0`；RC.13
  继续复用既有 PostgreSQL 与 Redis，RC.12 的 `9892` 预览、容器、数据卷和镜像未改动
- 最终镜像 Cypress 验收为 `9 passing`、`0 failing`、`0 skipped`，耗时 `1:41`；覆盖
  空白草稿不落库、项目创建与选择、模型切换不重建 iframe、DSH 原生标题持久化、
  Files、真实 PTY 工作目录与关闭、当前新闻检索及四种模型协议的联网检索
- 验收结束后，测试用户的 `39` 条对话中占位标题为 `0`、活动运行任务为 `0`、遗留
  测试项目为 `0`；E2E executor、PTY 租约、测试视频及四个 RC.13 中间镜像均已清理

## [0.6.0-rc.12] - 2026.08.25

RC.12 重新明确 OpenWebUI、DSH、Workspace、Files 与 Terminal 的职责，并移除同一
对话内模型状态回传导致整份 DSH iframe 重载的主要卡顿。该版本仍使用四个共享热
DSH Worker；用户执行资源继续按需进入同一个 executor，不为每个用户或每个终端
标签复制 DSH 进程。

### Product Contract

- 空白对话在首条消息前显示工作区选择，默认是“无工作区”；该状态不挂接共享项目，
  但底层仍保留服务端派生的对话私有目录作为文件与 Shell 的安全执行范围
- 用户可以在首条消息前选择自己拥有的项目；首条消息被接受后范围固定，Files、
  Terminal 与模型文件工具始终使用同一个服务端校验后的目录
- 右上角统一为真实 Tools 菜单，只列出已经可用的 Files 与 Terminal；Files 使用
  右侧详情层浏览目录，并实际预览 Markdown、PDF、图片、代码和文本
- Terminal 固定为底部可调高度 Dock，最多四个标签。每个标签是独立 PTY 和租约，
  但四者复用同一个用户 executor；隐藏标签保持连接，关闭标签只释放对应 PTY，
  关闭 Dock 或切换对话会释放全部标签
- 空白对话选择范围、打开 Files 或打开 Terminal 都不会创建 OpenWebUI Chat；只有
  首条有效消息被 DSH 接受后才物化持久对话

### Performance

- 同一对话和语言内，OpenWebUI 延迟返回的模型目录或当前模型状态不再重建 iframe，
  因而不会重复加载 DSH plugin graph、模型目录、会话投影和前端 bundle
- 首次 iframe URL 仍携带 Host 模型；挂载后由 DSH 持有模型选择。切换对话或语言
  仍创建新文档，显式 Retry 仍执行真实重载，未放松同源和活动窗口校验
- xterm 实例与 PTY 只在用户首次打开 Terminal 时创建；新增标签只申请另一
  个有界 PTY，不创建第二个 executor，也不改变四个共享 DSH Worker
  的容量模型
- Files 直接使用 DSH 文档中已经验证的工作范围，打开时不再重复调用 Workspace
  绑定查询；首个真实请求就是按当前 Session 约束的目录列表
- 工作区改绑从右侧 Files 面板中移除，只保留首条消息前的单一入口；删去重复组件、
  文案与分支，避免详情区同时承担目录浏览和会话所有权变更

### Fixed

- 修复模型选择或目录状态晚到时整份原生 DSH 界面闪烁、重新加载并丢失局部状态
- 修复 Files 与 Terminal 作为两个分散图标时入口语义冲突，统一为可验证的 Tools
  菜单，同时不伪造尚未实现的 Review、Browser 或 Side chat
- 修复 Workspace 面板在对话开始后仍提供改绑操作，改为以 `session.blank` 作为唯一
  可选条件，并把私有目录在产品界面中正确表示为“无工作区”
- 修复 Markdown 文件只能按源代码查看；现在通过 DSH 原生 Markdown renderer 展示，
  大文件仍受 2,000 行或 512 KB 的既有限制
- 修复 Read 工具卡片把模型调用参数重新解析为文件位置；Files 现在使用 Host
  已解析并限制在当前 Session 内的权威路径，避免展示标签与实际文件错配
- Terminal 前后端增加稳定 `slot 0..3` 协议，slot 参与 PTY id、进程内 key、Redis
  lease、WebSocket 和 DELETE 校验；slot 0 保持旧 PTY id，避免无意义的兼容迁移
- 修复用户 executor 轮换后 Files 仍命中旧路由和 `aiohttp` DNS 缓存、持续等待五分钟
  才恢复的问题；只对目录列表、父目录探测和文件读取清除精确缓存并重试一次，
  `mkdir` 等非幂等写操作不会在结果不明时重放，也不会回退到共享 DSH Worker
- 标题生成恢复为 OpenWebUI 原生任务路由，读取持久化的 task model、开关和 prompt；
  仅原子替换占位标题，用户手工标题不会被迟到的自动结果覆盖

### Verification

- DSH 完整 GUI 回归：`3971 passed, 1 skipped`；Workspace、Files、Terminal、布局与
  Boot 聚焦回归：`115 passed`；DSH 完整 Web 组装与无密钥回放：
  `262 passed, 15 skipped`；文档门禁：`28 passed`
- OpenWebUI iframe/PPTX 桥接回归：`12 passed`；后端 draft、Workspace、Terminal、
  模型目录与 Agent 契约聚焦回归：`66 passed`；DSH 客户端类型检查、生产 Web 构建
  与 `git diff --check` 通过
- 本次 DSH API Proxy 协议回归 `394 passed`，Host 与 Client TypeScript 类型检查通过；
  标题恢复和 executor Workspace 路由回归 `40 passed`，持久覆盖层离线回放通过，
  overlay SHA-256 为 `544f61ac8a071c3fbaf35ec018ca6eff7d1e214c371d15d1e14034f0c6f66c83`
- RC.12 最终候选镜像为 `wanglabai:0.6.0-rc.12-20260825-065345`，Image ID 为
  `sha256:fc2528398d293aa058ed94fec752ffa6f093d88f02b815895ca4f5ff16c081ae`；OCI
  version 为 `0.6.0-rc.12`，revision 如实标记为
  `53637f90cf943d355a11eff55c40731719e3e7ff-dirty-rc12-continuation`，未移动或重建
  既有 `v0.6.0-rc.12` 标签，也未伪装为发布提交 SHA
- 独立 `9892` 预览的 WebUI、四个共享热 DSH Worker、PostgreSQL 与 Redis 七个服务
  均健康；回收无 PTY 租约的旧 executor 后，浏览器重新触发的 executor 已确认使用
  同一 `065345` 镜像，RC.11、生产 `3001`、候选 `9876` 与旧 RC 容器和数据卷均未改动
- 最新镜像真实 Chromium 复验中，认证后 composer 就绪耗时 `1545 ms`；Files 与
  Terminal 的服务端工作目录完全一致，slot `0/1` 两个真实 PTY 均可创建、切换和
  `204` 释放，输出中无 `can't access tty` 或 job-control 错误，浏览器错误为 `0`；
  空白操作前后 Chat 数保持 `7 -> 7`
- 宽屏布局实测 Files 为右侧 `358 x 619` 面板，Terminal 为底部 `1387 x 279` Dock；
  Markdown 加粗、代码、图片和 PDF 预览通过，PPTX 实际渲染为 `1058 x 595`，非白
  像素 `16500`（`2.62%`），不是空白占位图
- 同一浏览器文档内切换模型时 iframe navigation 保持 `1 -> 1`；ChatGPT 的 `Low`
  effort 切换到 Grok 再返回后仍恢复，回复头像直接读取管理员模型图标 URL，不再叠加
  WangH 默认标志
- ChatGPT 5.5、Claude haiku 4.5、Gemini 3.5 flash 与 Grok 4.5 四模型并发联网搜索
  墙钟时间 `65.6s`，Deepseek v4 flash 独立搜索 `62.2s`；五者均由统一
  provider-neutral `web_search` 得到 `state=ok`、正确模型路由、完整回复和异步标题
- 最终镜像 Cypress 验收 `7 passing`、`0 failing`、`0 skipped`，耗时 `2:55`；直接
  复用宿主现有授权显示服务，没有安装系统包。认证、空白草稿、管理员模型目录、
  DSH 原生标题、Files、双标签真实 PTY 与 `204` 释放、Deepseek 搜索和四种原生协议
  的 provider-neutral 搜索全部通过，截图为 `0`，测试视频在记录结果后已删除
- 验收结束后无运行中的 RC.12 用户 executor、PTY WebSocket、Cypress 进程或测试
  Redis key；误建 RC.13 与两个被替代的 RC.12 中间镜像已删除，构建缓存和仍被运行
  容器引用的历史镜像保留

## [0.6.0-rc.11] - 2026.08.24

RC.11 是 RC.10 真实浏览器验收后的标题持久化收口版本。DSH 已经生成的 provider
标题现在会从原生 `session.history` 包装项中正确解出并条件写回 OpenWebUI Chat；
用户手工改名仍优先。该版本继续沿用四个共享热 DSH Worker，并以独立 `9891`
预览验证完整 WanglabHarness 主路径。

### Product Contract

- 新对话首选模型由 OpenWebUI 管理员可见模型决定；初始 reasoning effort 使用 DSH
  对该模型和协议解析出的默认档位，随后按“用户 + 精确模型”记住上次选择
- 用户模式只显示 Minimal 与 Work。Minimal 保留文件、Shell、联网检索与按需
  Skills；Work 提供完整的 WangH Agent 工作区，并增加计划、委派与工作流
- 新对话可在首条消息前选择“本对话独立文件”或已有项目；首条消息后工作范围固定，
  文件工具、Workspace 面板与底部 Terminal 始终使用同一服务端派生目录
- “能力”面板按对话启用或关闭已安装 Skills，并支持全部启用/关闭；选择同样在首条
  消息后固定。模式负责基础工具组合，能力选择不伪造未安装插件
- 每轮统计显示本轮费用与对话累计费用；费用未结算时显示明确 pending 状态，不以
  token 估算冒充 New API 实际账单
- 上下文快照以“运行环境 / 工作区访问 / 操作确认 / WangH”呈现，不再把内部
  `sandbox:policy`、`approval:policy` 或错误品牌名直接暴露给用户

### Fixed

- 修复 `session.history` 的 `{event: ...}` 包装未被标题回收器解包，导致 DSH 标题已在
  原生界面显示、OpenWebUI 侧边栏仍长期停留在 `New Chat` 的问题
- 候选模型选择器测试改用真实 ARIA 语义，并移除 Cypress 13 不支持的 CSS
  attribute 大小写标志
- 候选测试用户显式获得全部管理员启用模型的只读权限，避免从旧候选导入的用户 ID
  grant 让协议矩阵静默缺少私有模型
- 跨协议联网验证使用管理员已正确配置且有可用渠道的 `Grok 4.5`，不再把
  `Grok 4.2 multi-agent` 的上游无渠道错误误判为工具适配失败

### Verification

- 标题聚焦回归：`8 passed`；Workspace、Terminal、模型目录、reasoning、标题、
  项目与运行模型相关回归：`139 passed`
- RC.11 不可变镜像为 `wanglabai:0.6.0-rc.11-20260824-232429`，Image ID 为
  `sha256:b5e2bfd9823518224b5f3078a025892bd573b468c02e488f31688cd5e7b6db4a`；
  OCI version 为 `0.6.0-rc.11`，revision 为
  `4e8fce5eec58b056b3795d31d72b8260dd2070c5`
- 独立 `9891` 预览的 WebUI、四个共享 DSH Worker、PostgreSQL 与 Redis 七个服务
  均健康；从 RC.10 仅迁移 `37` 个管理员模型及其 `74` 条当前有效授权，过滤
  `428` 条已删除模型的孤儿授权，且 `8` 个 URL、密钥与协议槽位一一对齐
- RC.11 最终浏览器验收为 `7 passed, 0 failed`，覆盖空白 draft、项目与模型选择器、
  原生标题持久化、Workspace、真实 PTY、当前新闻搜索，以及 DeepSeek Chat
  Completions、GPT/Grok Responses、Claude Messages 与 Gemini `v1beta` 的跨协议
  `web_search`；生产 `3001` 与 RC.7/8/9/10 均未覆盖或重启

## [0.6.0-rc.10] - 2026.08.24

RC.10 收口 RC.9 浏览器验收中暴露的共享运行时竞态和偶发搜索失败。Workspace 与
Terminal 不再依赖模型目录初始化；Terminal 的租约、generation、锁和心跳由 Redis
在所有 WebUI Worker 间协调；模型目录按管理员配置签名保持热缓存。标题辅助请求在
所有 pi-ai 协议上关闭思考，provider-neutral 搜索则在同一个 25 秒截止时间内重试
纯传输失败。本版本继续使用四个共享热 DSH Worker，并独立发布到 `9890`。

### Changed

- Workspace drawer 和 Terminal Dock 优先解析会话已经固定的目录，只在全新 draft
  尚无 AgentSession 时加载一次管理员模型目录；打开文件或终端不再等待 provider
- DSH 管理模型投影以完整配置签名为缓存身份；签名未变时不重复调用
  `settings.describe`，管理员模型失效事件仍会精确清除所有 Worker 的缓存
- Workspace 绑定以数据库 compare-and-swap 处理多标签页和多 WebUI Worker 并发；
  draft 轮换后继续以稳定 `draft_route_id` 查找同一 nullable-chat Session
- Terminal 的 created/attached lease、generation、分布式互斥和心跳全部写入带发布
  前缀的 Redis；POST、WebSocket 和 DELETE 可落到不同 WebUI Worker
- 标题用途不继承主对话 reasoning：OpenAI/Grok/Gemini 省略 effort，Anthropic
  Messages 明确发送 disabled，从而把小额输出预算全部留给可见标题
- Exa MCP 搜索只对 `fetch` 传输异常最多重试三次并指数退避；HTTP、解析错误、调用方
  取消和超时不重试，所有尝试共享原有 25 秒总截止时间

### Fixed

- 修复 Workspace/Terminal 点击后被首次模型目录发现阻塞，表现为按钮无响应或延迟
  数秒才出现模型选择的问题
- 修复 Terminal POST 与 WebSocket 落在不同 Worker 时 lease 不可见，以及旧 socket
  关闭时误删新 generation PTY 的竞态
- 修复两个标签页同时选择不同 Workspace 时后写覆盖先写，以及 draft 轮换后返回
  `404` 的问题；冲突现在稳定返回 `409 workspace-changed`
- 修复 Claude 标题的 thinking 最小预算大于标题 token 上限，并补齐 Grok 等模型的
  轻量标题路径
- 修复 provider-neutral 搜索因 Exa MCP 的瞬时 `TypeError: fetch failed` 直接终止，
  导致 Claude/GPT/Gemini/Grok 表现为各自搜索工具不兼容的问题

### Verification

- Backend 全量回归：`396 passed`；Workspace、Terminal、catalog、reasoning 与标题
  聚焦回归：`120 passed`
- DSH pi-ai adapter 与搜索 provider：`54 passed`；DSH host/client TypeScript、定向
  Oxlint、两次完整 `doc-sync`（每次 `28 passed`）和双语配对均通过
- OpenWebUI 前端聚焦回归：`15 passed`；production build 与 Python compileall 通过
- 全仓 `svelte-check` 仍报告既有的 `368 errors / 6 warnings`，涉及 89 个未在 RC.10
  修改的旧 OpenWebUI 文件；发布构建与本轮功能测试不依赖该非门禁基线
- RC.10 不可变镜像为 `wanglabai:0.6.0-rc.10-20260824-221009`，Image ID 为
  `sha256:c10d6ae2df71c9bb3ee90b421cfd7ca914dc2d29f43f0166743a913b515ac821`；
  七个服务均健康，OCI version/revision 正确，生产 `3001` 与 RC.7/8/9 未变化
- RC.10 最终浏览器验收为 `5 passed, 2 failed`：Workspace/PTY、空白 draft、DeepSeek
  搜索及 GPT/Claude/Gemini/Grok 跨协议搜索全部通过；两个失败分别是 Cypress 13
  不接受 `[attr*=value i]` 与标题历史包装未解包，均由 RC.11 修复

## [0.6.0-rc.9] - 2026.08.24

RC.9 是 RC.8 真实候选验收后的收口版本。RC.8 的不可变镜像成功启动了四个共享
DSH Worker、Workspace 和 Terminal，但浏览器测试发现首条 prompt 在 draft Chat
物化前错误地按 `chat_id` 创建第二个 AgentSession，触发唯一约束后的空结果查询，
导致标题和所有模型调用都无法开始。RC.9 修复该事务边界，并进一步减少首次模型
初始化请求、隔离 Skills 异步状态和补齐发布镜像身份。

### Changed

- 首条 native DSH prompt 明确复用 `chat_id=NULL`、以 `harness_session_id` 绑定的
  browser draft Session；Run 准入成功后再把同一 Session 与 Chat 原子绑定
- 首次模型选择只调用一次 DSH `session.selectModel`：存在当前用户/精确模型历史偏好
  时发送该 effort，否则省略字段，由 DSH adapter 返回精确默认值并写回用户偏好
- Skills 目录和选择结果绑定当前 `sessionId` 生命周期；切换对话、重新挂载或卸载时
  旧请求不能覆盖新会话状态，待处理目录请求会主动取消
- Cypress 候选护栏显式支持 RC.7/RC.8/RC.9 的隔离目标，URL 端口必须与声明目标
  一致，生产 `3001` 仍在配置加载阶段硬拒绝
- 镜像 OCI `source`、`url`、`version` 与 `revision` 全部由 WanglabHarness 发布参数
  覆盖，不再继承 OpenTerminal 基础镜像的仓库地址和 `main` 版本

### Fixed

- 修复新对话首条消息返回 `No row was found when one was required`，从而连带导致
  Grok/Claude/GPT/Gemini/DeepSeek 标题、普通回复和联网搜索全部无法执行的问题
- 修复首次选模型为读取 adapter 默认值额外串行调用 `session.models`，造成新对话
  初始化多一次网络往返和目录竞争的问题
- 修复旧会话的慢 `listSkills` / `selectSkills` 响应覆盖刚切换的新会话，以及组件
  卸载后仍更新状态的问题
- 修复 RC.8 E2E 脚本已经支持 `9888`，但 Cypress config 仍只允许 `9876`，导致
  浏览器在任何业务断言前退出的问题

### Verification

- Backend 全量回归：`393 passed`；首条 draft 准入、reasoning 和标题聚焦回归：
  `67 passed`
- OpenWebUI 前端聚焦回归：`15 passed`
- DSH GUI/Host 全量回归：`3960 passed, 1 skipped`；package TypeScript 与定向
  Oxlint 通过
- 在 RC.8 隔离数据副本上以诊断覆盖验证完整浏览器链路：`7 passed`，覆盖空白 draft
  不落库、首条消息单次物化、原生标题、Workspace drawer、真实 PTY、DeepSeek Chat
  Completions、GPT Responses、Claude Messages 与 Gemini `v1beta` 的 `web_search`
- RC.9 不可变镜像为 `wanglabai:0.6.0-rc.9-20260824-210652`，Image ID 为
  `sha256:7395f667f336ea90966eb0d8c14fc00c7892a2ed36f9ddfb8ba9c56617a5735c`；七个
  服务均健康，OCI version/revision 正确，生产 `3001` 和 RC.7/8 资产未变化
- RC.9 原始镜像浏览器 E2E 为 `6 passed, 1 failed`；唯一失败是 Claude 搜索调用
  Exa MCP 时发生瞬时 `TypeError: fetch failed`，后续四个 DSH Worker 连通性均为
  HTTP 200；RC.10 在 provider 内的有界重试专门修复该传输失败

## [0.6.0-rc.8] - 2026.08.24

RC.8 收敛新对话从模型选择、工作模式、Workspace 到执行能力的完整产品语义。首次
选择模型时直接使用精确模型在 DSH catalog 中声明的 reasoning 默认等级，后续按
用户和模型恢复其最后一次选择；空白对话可以在首条消息前选择独立目录或已有项目，
首条消息提交后才物化 Chat 并固定 Workspace。模式只向用户展示 `Minimal` 与
`Work`，Skills 和能力成为真实的会话级开关。本版本继续使用四个共享热 DSH Worker，
不会为每位用户启动独立 DSH，也不会修改生产 `3001 / wanglabai:0.5.10`。

### Added

- 新增用户级、精确模型级 reasoning effort 记忆；首次选择读取 DSH adapter 从模型
  catalog 解析出的 `defaultEffort`，用户主动切换后持久化，其他用户和其他模型互不
  影响，也不再生成 `default` 字符串或随机等级
- 新增嵌入式模型目录 warm cache：当前模型、管理员分组、头像、能力与 effort 元数据
  在重连和新对话间复用，并通过服务端 revision 精确失效，避免先出现占位模型再重建
  整个 DSH 前端
- 新增会话级 Skills/Capabilities 控制；浏览器选择写入持久事件，刷新和恢复后仍生效，
  Host 在执行入口再次过滤禁用能力，不依赖隐藏按钮或只改前端展示
- 新增每轮费用和对话累计费用展示；金额只读取 New API 权威 receipt，按 request id
  幂等归属到 AgentRun，前端用有上限的指数退避等待迟到结算，不用 token 数自行估价
- 新增空白会话 Workspace scope 控件：用户可在首条消息前选择本对话独立目录，或
  选择自己创建且未归档的共享项目；选择由服务端校验所有权并写入 draft session
- 新增 Workspace scoped PTY lease：普通对话按 `user + conversation` 隔离，项目对话
  按 `user + project` 复用；存活 lease 重开 Dock 时复用，关闭时显式释放
- 新增 WangH 嵌入式会话所有权架构说明，明确 OpenWebUI、DSH、WangH、executor、
  Workspace、Terminal 与持久 Chat 各自的职责及物化边界

### Changed

- 用户可见模式只保留 `Minimal` 与 `Work`；内部 `standard` id 仅作为兼容契约。
  Work 描述固定为“完整的WangH Agent工作区，支持编码、文件、 Shell、检索、计划与
  工作流。”，不再展示 Create/Standard/Creator 等交叉命名
- Minimal 从纯聊天壳增强为轻量完整工作区，保留文件、Shell、联网检索、Skills、
  用户询问与上下文压缩，仅移除计划、委派和工作流编排
- Workspace 固定为右侧可开关抽屉，Terminal 固定为底部 Dock；两者不再占用 Chat/
  Trajectory 模式，也不会互相替换或通过无行为的伪按钮打开
- 项目页回归项目 CRUD、搜索与归档，不再维护隐式的全局“当前 Workspace”；每个
  新对话独立选择 scope，提交首条消息后锁定，避免历史对话 cwd 被后续项目选择改写
- 标题生成统一进入 AgentRun 收尾路径；Grok、Claude、Gemini、DeepSeek 或主模型
  调用失败时都可继续同步标题，提示词明确要求概括而不是复制用户原文
- 标题请求使用当前模型实际支持的最低成本非 `off` reasoning 等级，保持各协议原生
  请求格式，不再向不支持的模型注入同一个硬编码 effort
- 模型选择器按 OpenWebUI 管理员标签分组并使用管理员头像；模型简介只在原生悬浮
  信息中展示，输入/输出 modality 保持图标语义，回复头像直接使用当前模型图标
- 系统提示、运行时 context injection、sandbox 与 approval 文案统一使用 WangH 产品
  语义；`@wanglab-ai/wangh-system-prompt` 在界面中显示为简洁的 `WangH`
- 会话统计恢复 DSH 原生 turns、steps、LLM、tool、TTFT、吞吐、input/output、cache
  read/write 与 reasoning 数据，不再用自造字段替换，同时追加权威费用而不改变 usage
- 空白新对话继续保持纯前端 draft；模型目录、Workspace 项目列表和 DSH shell 可以
  预热，但只有首条有效消息提交后才创建 Chat、Run 和持久会话记录

### Removed

- 删除 OpenWebUI 项目页内重复实现的 `ProjectWorkspace` 文件浏览器、全局 Workspace
  store、无效的文件夹打开入口及对应翻译；正式文件浏览只由 DSH 右侧 Workspace
  drawer 提供
- 删除旧 Standard/Create 用户文案、Creator 暗示和重复的模式介绍，只保留 Work
  产品名称与内部 `standard` 兼容值
- 删除系统提示中 DSH 产品名、`sandbox:policy`、`approval:policy` 等面向实现的前缀
  和生硬快照片段，改为模型可理解且缓存稳定的 WangH 运行边界说明
- 继续保持 Annotating、Good/Bad 单条消息 feedback、隐藏 capability 与相关测试
  fixture 全面移除；没有仅隐藏 UI 的残留路径

### Fixed

- 修复模型首次加载没有选择 reasoning、切换模型丢失用户上次 effort，以及不同用户
  共享偏好的问题；无 reasoning 能力的模型继续不发送 effort
- 修复模型目录打开数秒后才出现、切换模型时卸载重建前端、OpenAI 占位头像和蓝色
  DSH 图标交替闪烁，以及默认 W 图标覆盖管理员模型头像的问题
- 修复 OpenWebUI 管理员未启用或当前用户无权限的数据库模型进入选择器，以及同标签
  模型没有稳定归组的问题
- 修复空白新对话一打开就创建持久 Chat、左侧列表加载不到新标题、Grok 等非
  DeepSeek 模型主调用异常后标题收尾被跳过的问题
- 修复 Workspace 按钮和 Produced Files 的“在文件夹中显示”看似点击无反应、项目
  选择回流到聊天内容区、以及首条消息后仍可改变目录边界的问题
- 修复 Terminal 按钮不能展开、错误放入右侧详情层、重复点击产生多个 PTY、关闭后
  lease 未释放，以及 `/bin/sh: can't access tty; job control turned off`
- 修复折叠的 reasoning/trajectory 标题不解析 `**加粗**` 与 inline code 的问题；
  折叠标题现在复用受限的 Markdown inline renderer
- 修复 Skills 开关只改变界面、不约束真实工具执行，及恢复会话后丢失用户选择的问题
- 修复费用 receipt 晚于 turn/end 时永远不显示、轮询频率固定造成额外请求，以及多轮
  对话只显示最后一次请求金额的问题
- 修复同一项目的 Terminal 无法在会话间复用、普通对话误共享 cwd，以及已有活跃
  lease 重开面板时仍创建新终端的问题
- 修复 steering 浏览器回放中间态与 question composer 异步投影的竞态；完整 replay
  在单一测试进程下稳定通过

### Capacity And Security

- 继续运行四个常驻热 DSH Worker 服务全部用户；单用户最多四个顶层并发 Run，不把
  注册用户数映射为 DSH 进程数，500–1,000 个账号与 20+ 常驻用户不会线性扩进程
- executor 仍按用户懒创建，只承载文件、Shell 与 PTY；DSH Worker 不进入用户容器。
  Workspace 路径、项目 id、终端 lease 与 cwd 均由服务端从认证用户和 Session 派生
- Workspace scope 只能在未物化 draft 上设置；项目必须属于当前用户且未归档，首条
  消息提交后服务端拒绝重绑，浏览器不能越权选择其他用户目录
- Terminal 和模型工具使用同一用户 executor、不同 PTY；关闭 Terminal 只释放对应
  lease，不中断同 Workspace 的 AgentRun，空闲 executor 仍按 30 分钟策略回收
- 余额小于等于零的 Run 继续在物化 Chat 或调用 provider 前拒绝；费用以 New API
  consume log/receipt 为准，不信任浏览器金额或模型自报 usage

### Verification

- Backend 全量 unit（模型、检索、标题、Workspace、Terminal、计费与并发）：
  `392 passed`；发布契约聚焦：`123 passed`；标题与 relay 生命周期聚焦：
  `26 passed`
- OpenWebUI 前端聚焦回归：`15 passed`
- DSH GUI/Host 全量测试：`3957 passed, 1 skipped`
- DSH RC.8 最终聚焦回归：`320 passed`，覆盖模型目录、Workspace/Terminal、
  Skills、统计、标题、sandbox 与 Host 执行边界的 `16` 个测试文件
- DSH Web built replay：`79 passed, 1 skipped` 个测试文件，`262 passed, 15 skipped`
  个测试；完整独占运行耗时 `518.36s`
- DSH client TypeScript、OpenWebUI production build、Python compileall、Markdown
  wrap、文档双语配对、链接与引用门禁及 `git diff --check` 均通过
- RC.8 不可变镜像为 `wanglabai:0.6.0-rc.8-20260824-201912`，Image ID 为
  `sha256:0d2ccc46f0a8cc38e327f5dffe301d8e99de28670b4baced5cc2508cb3aa3d45`；WebUI、
  四个 DSH Worker、PostgreSQL 与 Redis 均健康，且生产 `3001`、RC.7 `9876`
  未变化
- RC.8 原始镜像浏览器 E2E 为 `4 passed, 3 failed`；失败均由首次 draft Session
  重复创建触发，故 RC.8 未被宣告为可用候选，标签和镜像保持冻结并由 RC.9 取代

## [0.6.0-rc.7] - 2026.08.23

RC.7 修正候选环境中仍会把模型名称、连接协议、推理能力与搜索结果解析器混为一体
的问题。模型目录和运行时统一采用 DSH 官方 `llm-pi-ai` profile；DeepSeek 固定使用
OpenAI Chat Completions，Claude、GPT/Grok 与 Gemini 保持各自原生协议。联网搜索
由各协议编码同一个标准函数工具，实际执行统一交给中立检索 provider，不再启动第二个
LLM 请求，也不再用另一个模型家族的 parser 猜测响应。本版本只新增不可变候选镜像并部署到
`127.0.0.1:9876`，保留 `v0.6.0-rc.6` 及生产 `3001 / wanglabai:0.5.10`。

### Added

- 新增官方 DSH/pi-ai provider profile 投影：route 使用 `catalogProvider`、`api`、
  `baseURL`、`apiKeyEnv`，model 使用 `id` 与 `catalogModelId`；模型能力、上下文、
  modalities、reasoning effort 和兼容开关由安装的 DSH catalog 继承
- 新增 `wanglab-mcp` 中立搜索 provider；Chat Completions、Responses、Messages 与
  Gemini 仍由各自 DSH adapter 编码标准 `web_search` 函数调用，实际搜索只执行一次
  MCP 请求，不产生辅助模型 token 与额外计费
- 中立搜索对响应大小、URL、25 秒 deadline、调用方取消、引用来源和错误类型执行
  有界校验，分别返回 `WEB_PROVIDER_ERROR`、`WEB_SEARCH_TIMEOUT` 与 `WEB_ABORTED`
- 新增候选数据库幂等迁移，把历史 Anthropic 连接中混入的 DeepSeek 行移动到
  OpenAI Chat Completions 连接，并为可由原生模型 id 唯一验证的旧行补上
  `catalogProvider`、`provider_family` 与原生 `protocol`；管理员别名、标签和
  未知模型不会参与推断，`urlIdx` 保持不变
- 新增每用户顶层 AgentRun 原子并发上限，默认 `4`；与 DSH background job、UI
  Terminal PTY 和模型 Shell/Terminal 工具的并发额度独立
- 新增跨 Run 稳定的私有 `replayIdentity`；它绑定持久会话、原生协议、公开／目录
  模型及无凭据上游连接指纹，不参与路由、授权、凭据、计费或工具权限

### Changed

- DeepSeek catalog route 固定为 `openai-completions`；Claude 使用
  `anthropic-messages`，GPT/Grok 使用 `openai-responses`，Gemini 使用
  `google-generative-ai`。WangH relay 不再把 DeepSeek 请求伪装成 Messages
- `session.models` 一次返回当前选择和完整授权目录；新对话不再额外请求
  `llm.models`，管理员启用且当前用户有权访问的模型仍是唯一目录来源
- 空白对话在管理员模型目录仍异步加载时即可启动 DSH；只有已完整识别为纯生图的
  模型选择才进入 Drawing，普通聊天不再等待第二次目录请求后重新拼接界面
- 管理员创建、导入、同步、开关、编辑、授权或删除模型后立即失效组合目录和 DSH
  Worker 同步快照；普通模型切换继续读取 worker 级热目录，不按对话重复探测 provider
- WangH 嵌入式模型目录不再响应共享 Worker 中其他 Run 的 `llm-pi-ai` 路由广播；
  独立 DSH 保留实时失效，嵌入式会话在重连和显式加载时刷新
- 每次 Prompt 只写入当前模型路由的 run credential；删除已禁用 hosted-search 路径
  遗留的额外 credential 写入和清理 RPC
- reasoning 未显式选择时继续省略，不生成 `default` 或随机值；用户明确选择后按
  用户和模型持久化，实际可选等级和默认值由 DSH catalog adapter 决定
- 单用户最多同时占用四个有效顶层 Run lease；同一 Run、同一 owner 的重试保持
  幂等，不增加 attempt 或 lease generation，不同用户之间不互相占用额度
- DSH 文档图生成器识别 `@wanglab-ai/wangh-*` overlay 包，生成目录和双语文档不再
  遗漏 `wangh-system-prompt`

### Removed

- 全面删除 Annotating/message-feedback capability：移除 host package、浏览器 UI、
  RPC/action、composition、测试快照、文档目录、依赖和生成清单，不保留空按钮或
  隐藏入口
- 删除候选环境固定搜索模型和 DeepSeek 专用全局搜索默认值；不同会话不会再共享
  可变的搜索 model/provider 状态
- 删除模型选择器的重复目录请求和只投影 current model 的临时兼容逻辑

### Fixed

- 修复 Claude 搜索返回 `Hosted Anthropic Messages search returned no
web_search_tool_result block`、GPT 搜索等待超时，以及 Responses/Gemini 结果被
  DeepSeek 专用 `web_search_results` parser 拒绝的问题
- 修复 Anthropic Messages 兼容网关只保留相邻两条 user 消息中的最后一条，导致
  Claude 看见运行上下文却看不见用户任务的问题；仅 Messages 协议在序列化时合并
  相邻 user 内容，其他三种协议的历史保持不变
- 修复同一会话进入下一 AgentRun 后，Gemini 原生思考／工具签名因 run-scoped
  provider 变化而丢失的问题；有稳定身份时写 replay v3，旧 v2 保持兼容，身份、
  API 或模型不匹配时降级为 `dsh-foreign` 并删除签名
- 修复历史 New API 连接把 DeepSeek 和 Claude 放在同一个 `api_type=anthropic`
  slot 后，DeepSeek 仍错误发送 Messages 请求的问题
- 修复模型切换时重复拉取目录、先渲染 OpenAI 占位图标再卸载并重建 DSH、以及空
  目录把聊天错误留在 unresolved 状态造成的明显卡顿
- 修复管理员保存模型后 DSH 选择器最多继续显示 30 秒旧目录的问题
- 修复折叠状态的 reasoning/trajectory 标题把 `**加粗**` 当作纯文本显示的问题；
  标题现在复用安全的 Markdown inline token renderer
- 修复交互式 Shell 只有 PTY slave、却没有 controlling terminal，导致 `/bin/sh`
  输出 `can't access tty; job control turned off` 的问题
- 修复 DSH overlay 文档生成把 WangH 私有包误判为第三方依赖，导致清理
  Annotating 后文档生成和 README 配对门禁失败的问题
- 修复硬编码单用户并发 `1` 使第二个正常对话被拒绝的问题；SQLite 使用
  `BEGIN IMMEDIATE`，PostgreSQL 使用用户 Workspace 行锁，确保第 5 个并发 Run
  才被原子拒绝

### Runtime And Verification

- DSH 继续由四个常驻热 Worker 共享多用户 Session；登录、模型切换和空白对话不
  创建每用户 DSH 进程
- executor 仍按用户、按需创建并在多个对话间复用；会话 cwd 由服务端派生。关闭
  Terminal 只释放对应 PTY，executor 在无 PTY/任务后按 30 分钟空闲策略回收
- Workspace drawer、目录读取、Terminal 创建、WebSocket/xterm、真实 PTY 命令与
  workspace cwd、显式关闭及 `DELETE 204` 已通过浏览器链路验证；仅打开空白页不会新增 chat 记录
- 发布验证覆盖后端协议/目录/搜索/并发、DSH provider/web/tool、文档生成与双语
  配对、前端聚焦单测和 production build；生产容器、数据卷与端口不参与候选滚动
- 本次候选运行镜像为 `wanglabai:0.6.0-rc.7-20260823-151457`，digest 为
  `sha256:89365ded660f8186b8b4d5f0c0906c46f702181655a48182a1cd3394af3f19de`；
  WebUI 与 4 个 DSH worker 均为 `healthy`，只绑定 `127.0.0.1:9876`。实际 smoke
  覆盖 DeepSeek Chat Completions、Claude Messages、GPT/Grok Responses、Gemini
  Generative AI 四种协议及四路 `web_search`，均完成且无 `AgentRun` 错误；模型
  选择、管理员头像、用户级 reasoning 记忆、Workspace 200、Terminal 200/204
  和空白 draft 不入 chat 列表均已通过 API 链路复核。宿主未安装 `Xvfb`，因此
  Cypress 在启动阶段退出；同一浏览器链路改用仓库已有的 Playwright headless
  Chromium 实测通过：右侧 Workspace drawer、项目选择器、底部 Terminal dock、
  `/dev/pts/0` controlling PTY、关闭 lease 及无 Annotating 均符合预期。

## [0.6.0-rc.6] - 2026.08.22

RC.6 把 WanglabHarness 从协议和界面拼接收敛为明确的运行时契约：模型请求与联网
搜索按当前模型的原生协议执行，reasoning 默认值回归 DSH adapter，Workspace
成为会话目录的真实文件浏览器，Terminal 成为可独立关闭和释放 PTY 的底部 Dock。
本版本只构建新的不可变候选镜像并部署到 `127.0.0.1:9876`，不覆盖任何既有 RC
标签，也不修改生产 `3001 / wanglabai:0.5.10`。

### Added

- 新增按运行路由冻结的搜索上下文；一次工具调用内的多个查询共享同一
  provider、model 与 protocol，模型切换和并发用户不会串线
- 新增 DeepSeek Messages 原生 `web_search_20260209`、Claude Messages 原生
  `web_search_20260318`、GPT/Grok Responses `web_search` 与 Gemini
  `googleSearch` relay、引用和 grounding 解析
- 新增会话级 `host.listDirectory`、`host.createDirectory` 与 `host.readFile` RPC，
  支持右侧目录树、面包屑、新建文件夹、文本/代码/图片/PDF/二进制有界预览
- 新增独立 `shell.bottom` Terminal Dock；xterm 只在用户打开时加载，关闭或切换
  会话会断开 WebSocket、发送幂等 lease `DELETE` 并释放 PTY
- 新增窄屏详情覆盖层：正常列布局无法容纳已打开 Workspace 时，不再把它压成
  不可见的 `0px` 列

### Changed

- 未设置 reasoning 偏好时不再生成 `default` 或随机 effort，直接省略该字段，
  由 DSH 模型 adapter 根据精确模型能力选择；用户明确选择后按用户和模型记录
- Chat Completions、OpenAI Responses、Anthropic Messages 与 Gemini 保持各自
  request body、工具、thinking/reasoning、流事件、usage 与缓存语义
- Chat-only 模型的搜索使用管理员配置的中立搜索 provider；不支持目标路由时返回
  结构化可用性错误，不再静默落入 DeepSeek parser
- Workspace 从会话视图环移到右侧常驻 drawer，Terminal 从 details mode 移到
  独立底部行；二者可以同时打开，Chat、Trajectory 与 composer 不会被卸载
- `skill` registry 与 `skill-filesystem` 恢复为 host 单实例；standard preset 仅保留
  面向模型的 `tool-skill`，项目技能根由当前会话 cwd 决定

### Fixed

- 修复 GPT、Claude 或 Gemini 搜索结果被 DeepSeek 专用文档解析器拒绝并显示
  `DeepSeek Responses returned no valid web_search_results document` 的问题
- 修复共享 DSH worker 通过进程全局搜索配置导致不同用户、不同模型相互覆盖路由
  的并发风险
- 修复首次进入模型时强制或随机选择思考等级，造成用户偏好不稳定和缓存身份漂移
  的问题
- 修复产出文件的“在文件夹中显示”、读取工具文件路径和顶部文件按钮执行回调后
  面板仍被布局压为零宽，看起来完全没有反应的问题
- 修复 Terminal 与 Workspace 互相替换、关闭面板后 PTY 仍存活、切换对话保留旧
  Terminal，以及 xterm 在首屏无条件加载造成初始化开销的问题
- 修复 preset 内重复挂载 filesystem provider 导致 host RPC 无法找到正确 package
  scope identity、项目 Skills 发现边界与会话 cwd 不一致的问题

### Compatibility And Capacity

- OpenWebUI 管理员启用且当前用户有权访问的模型仍是选择器唯一来源；数据库全量
  模型、图片模型、失效连接和过时别名不会进入 DSH catalog
- 四个常驻热 DSH Worker 继续服务多用户 Session，不是每用户启动一个 DSH；单
  用户并发上限保持 `4`，executor 只在首次文件、Shell 或 Terminal 操作时懒创建
- 负余额在创建 Run、物化 Chat 或调用 provider 前拒绝；四种协议继续使用 New API
  request id 与权威 consume log 做幂等结算
- 浏览器不能指定 executor、workspace root、terminal id 或 lease；全部身份和路径
  由服务端从已认证用户与 Session 绑定派生

### Verification

- DSH provider-specific search、model selection、Workspace/Terminal 客户端聚焦回归
  已通过；候选镜像内的 DSH host/client/web build 成功
- 后端模型、reasoning、搜索 relay、Workspace RPC 契约在安装
  `pytest-asyncio` 后 `70 passed`
- 候选 immutable 镜像为
  `wanglabai:0.6.0-rc.6-20260822-2150`，image digest
  `sha256:1f360b53bbb17822f09e0d7712840baff4c7edcd31b59acf938b04ffe0f7ecf5`；
  WebUI、四个共享 DSH Worker 与新建的按需 executor 已滚动到该镜像并保持
  healthy；已有 active executor 按 idle-only rollout 策略保持运行，未被强制中断
- HTTP/API 冒烟确认冷启动时空白 draft 可直接读取 Workspace、Terminal 可建立并
  关闭 lease（`DELETE 204`），且未产生额外聊天记录；模型目录预热后仍只返回管理员
  授权模型。Cypress 宿主缺少 `Xvfb`，本轮未宣称浏览器套件通过
- provider 路由审计确认 OpenCode 风格的 `provider/model` 身份与模型原生 variant、
  reasoning、cache 语义保持分离；DeepSeek Messages、Anthropic Messages、OpenAI
  Responses 和 Gemini `googleSearch` 使用各自 hosted-search wire
- 生产 `open-webui` 仍为 `wanglabai:0.5.10`、`3001`；已清理未被容器引用的旧 RC
  镜像，保留生产、当前候选和运行时基础镜像

## [0.6.0-rc.5] - 2026.08.22

RC.5 收口两个仍阻止真实使用的问题：嵌入 WangH 后 Workspace/Terminal 虽然完成后端 RPC 与 PTY 建立却被布局压成不可见的 `0px` 列，以及管理员连接继续用自定义模型字符串表达协议和模型变体，导致路由语义不稳定、reasoning 被错误建模为另一个模型并降低缓存复用。本版本不覆盖 `v0.6.0-rc.4`，只发布新的不可变候选镜像到 `127.0.0.1:9876`。

### Added

- 新增 OpenCode 风格的连接级模型配置：`api_type` 明确选择 `chat`、`responses`、`messages` 或 `gemini`，`models` 以精确上游模型 id 为键，并只携带显示名称与可选 family 元数据
- 新增结构化模型映射的解析、校验、去重和路由回归；管理员模型目录、DSH relay、兼容 API、搜索辅助路由与模型发现共享同一个解析器
- 新增四协议 payload 恒等测试，固定 `messages`、`tools`、`thinking`、`reasoning`、`metadata`、prompt cache key 和未知嵌套扩展字段在 relay 前后保持不变
- 新增嵌入式窄视口浏览器断言：Workspace 与 Terminal 抽屉必须具有非零矩形、位于 iframe 内，并且 Terminal 在用户显式关闭前不能发送 PTY lease 删除请求

### Changed

- reasoning effort 不再通过附加模型 id、`mix_think` 或连接别名表达；DSH 继续根据模型适配器声明可用等级，并按用户、按模型保存上一次明确选择
- 新建连接只展示四种真实供应商协议，不再允许创建 `mix_think`；编辑旧连接时仍可读取并迁移其 instant model 到 Chat Completions
- 管理员重新保存连接时写入结构化 `models`；旧 `model_ids` 分号格式保持只读兼容，避免现有部署必须一次性迁移
- WangH relay 只把管理员选择解析为精确上游模型 id。消息拼接、工具 schema、thinking/reasoning、缓存字段、流事件与 usage 继续由 DSH 对应原生适配器拥有
- 独立 DSH 保留原三列让步布局；只有 WangH 嵌入模式在中心区与详情区无法并排时使用 iframe 内右侧覆盖抽屉

### Fixed

- 修复 WangH iframe 宽度小于 `CENTER_MIN + DETAILS_MIN` 时详情列被布局算法折叠为 `0px`，造成 Workspace/Terminal 点击成功、网络请求成功但用户看不到任何面板的问题
- 修复覆盖抽屉虽已显示、却仍位于新对话头部交互层下方的问题；文件、Terminal 与关闭按钮现在拥有完整点击区域，关闭 Terminal 会立即发送幂等 lease `DELETE` 并释放 PTY
- 修复覆盖抽屉拖拽仍以让步后的零宽度作为基准，首次拖动发生跳变的问题；拖拽现在使用实际显示宽度并受 iframe 可用宽度约束
- 修复连接配置把显示名、推理等级和上游模型 id 混在同一字符串中，导致相同模型产生多个不稳定路由身份、缓存键难以复用的问题
- 修复不同模型协议经过通用 OpenWebUI payload 规范化的风险；Chat Completions、Responses、Messages 与 Gemini 现在分别验证只替换 `model` 或完整保留 Gemini body

### Compatibility

- OpenWebUI 管理员启用且当前用户有权访问的模型仍是 DSH 选择器唯一数据源；结构化连接配置不会重新引入数据库全量模型、图片模型或失效 provider
- 模型显示名和 family 不参与 provider 路由，修改 UI 文案或分组不会改变上游模型身份与缓存语义
- 共享的四个热 DSH Worker、每用户最多四个并发任务、按需 executor、对话 cwd、计费准入与 New API 权威 receipt 边界保持不变

### Verification

- 后端模型配置与四协议 relay 聚焦回归 `66 passed`；Python 编译和 `git diff --check` 通过
- DSH `ui-layout` 全包 `63 passed`，全部 host/client GUI 测试 `4030 passed / 1 skipped`，严格 client TypeScript 检查通过
- DSH `test:web` 既存基线为 `219 passed / 50 failed / 15 skipped`；失败集中于上游旧快照和 fixture，本版本没有用刷新快照掩盖该基线
- DSH 双语配对、Agent Note 格式与 Markdown 行宽校验通过
- OpenWebUI 全仓 `svelte-check` 仍有既存的 `370 errors / 89 files` 类型债务；输出未包含本次修改的 `AddConnectionModal.svelte`，该基线债务未混入 RC.5 修复范围
- 最终不可变镜像 `1f1dd302e04d` 已部署到 `127.0.0.1:9876`；四个共享 DSH Worker、WebUI 与按需 executor 全部健康，生产 `3001 / wanglabai:0.5.10` 在滚动前后保持不变
- 真实 Chromium 验收通过：空白草稿不落库，首次 Prompt 只创建一个对话且收到原生生成标题，Workspace 为 `359x659`，Terminal 为 `341x641`，显式关闭收到 lease `DELETE 204`，原生 `web_search` 完成并返回助手答案
- `390x844` 窄屏验收通过：Workspace 为 `359x743`，Terminal 为 `341x725`；xterm 实际执行命令并显示 `WANGH_TERMINAL_OK`，随后显式释放 PTY
- 仓库 Cypress 启动器因测试宿主未安装 `Xvfb` 无法启动；相同产品流程由仓库锁定 Chromium 的 headless Playwright 直接完成，不以 DOM mock 或请求替身代替真实候选服务

## [0.6.0-rc.4] - 2026.08.22

RC.4 是面向真实候选验收的兼容性修订：继续使用共享热 DSH Worker，补齐四种原生模型协议、模型目录、联网搜索、权威计费、Markdown 思考区以及 Workspace/Terminal 的端到端验证。该候选只部署到 `127.0.0.1:9876`，不覆盖生产 `3001` 或既有 RC 标签。

### Added

- 新增独立的辅助搜索模型配置。会话模型继续由用户选择，`web_search` 可单独使用管理员启用且真正支持原生搜索的 Responses 模型
- 新增 Responses 搜索文档的严格校验：只接受完成的 `web_search_call`、有效 JSON Schema 输出及 HTTP(S) 来源，不再把普通文本或空结果伪装成搜索成功
- 新增管理员模型别名去重：按真实 provider/native model identity 保留精确模型，过滤过时的 provider-only `Deepseek` preset
- 新增 DSH 原生思考区 Markdown 渲染回归，推理文本中的粗体、列表和代码不再作为字面 Markdown 显示
- 新增负余额共享准入门：浏览器 DSH prompt 与公共兼容 API 都在创建 Run、物化 Chat 或调用供应商之前拒绝透支账户

### Fixed

- 修复非 DeepSeek 模型被通用 OpenAI payload 错误改写的问题；Chat Completions、OpenAI Responses、Anthropic Messages 与 Gemini `v1beta` 现在分别保留各自原生请求、流事件、工具块和 usage
- 修复 DeepSeek 会话调用联网搜索时强行使用 Anthropic 搜索格式，最终出现 `DeepSeek Responses returned no valid web_search_results document` 的问题；搜索现由独立的 `ChatGPT 5.5` Responses 路由执行
- 修复 New API 不支持搜索辅助字段 `max_tool_calls` 时返回 `400` 的问题；只在辅助搜索 relay 删除该可选字段，普通 GPT Responses 请求保持不变
- 修复搜索错误错误归因给 DeepSeek 的问题；供应商无有效文档时统一报告 Responses search provider，不再误导模型兼容性判断
- 修复模型目录把数据库发现行、失效连接、图片模型或重复别名混入 DSH 选择器的问题；目录只投影当前用户有权访问的管理员模型，并按 tags 合并分组
- 修复模型回复、推理区和模型选择器回退到默认 `W` 标识的问题；头像继续使用 OpenWebUI 模型页的原始 icon
- 思考区使用 DSH 原生 Markdown 渲染；推理等级不显示伪造的 `default`，每个用户按模型记忆上次明确选择，首次会话从适配器声明的可用等级中选择
- 修复非 DeepSeek 模型按 OpenWebUI 本地价格估算扣费的问题；四种 relay 都以 New API request id 精确关联 consume log，并用真实上游模型、quota 与费用幂等结算
- 修复空白新对话、打开 Workspace 或 Terminal 时提前写入左侧对话列表的问题；只有首条 prompt 被接受后才物化 Chat，标题继续由 DSH 原生标题模型生成
- 修复 Workspace/Terminal 图标仅有外观但没有实际后端行为的问题；右侧 details drawer 现在执行真实目录 RPC、PTY 创建、xterm WebSocket、关闭释放与确定性 cwd 隔离

### Compatibility

- `minimal` 与 `standard` 继续直接加载 DSH 随版本发布的真实 preset；WangH 未复制或缩减 standard 的文件、Shell、搜索、Skills、计划、目标、子 Agent、工作流和压缩工具 composition
- `standard` 只在产品界面本地化为“创造”，不存在第三套 Creator runtime；用户切换模式不会新建另一套 DSH 服务
- 四个共享 DSH Worker 持续热加载并承载多用户 Session；用户 executor 仍只在文件、Shell 或 Terminal 首次使用时按需创建，单用户并发上限保持 `4`

### Security And Billing

- 负余额实测返回 DSH `result.ok=false`，AgentRun 数量不变且没有供应商调用；JSON-RPC 的 HTTP 载体保持协议要求的 `200`
- Chat、Responses、Messages 与 Gemini relay 的每次结算都要求 New API 权威 request id；缺少或无法精确匹配的 receipt 进入待对账状态，不回退成本地猜价
- Workspace 路径、Terminal id、PTY lease、DSH worker、模型连接和搜索凭据继续由服务端从用户与 Session 所有权派生，浏览器不能自行指定

### Verification

- 后端 focused suite `80 passed`，DSH 搜索、推理与 UI suite `69 passed`；DSH host/client/web、Svelte production build 与 `git diff --check` 通过
- 浏览器候选验收 `6 passing`：认证、空白对话不落库、管理员模型目录、首条 prompt 与原生标题、Workspace/Terminal/PTY 释放、今日新闻原生 `web_search` 全部通过
- 真实协议矩阵通过：Chat Completions 使用 `ChatGPT 4o mini`，Responses 使用 `ChatGPT 5.5`，Messages 使用 `Claude haiku 4.5`，Gemini `v1beta` 使用 `Gemini 3.5 flash`
- 四类成功请求均取得 New API 权威 receipt、真实上游模型名与非零实际费用；模型目录 RPC 只返回 18 个可用管理员模型，分为 `China / Claude / Grok / Openai / Google`
- 候选 WebUI 与四个 DSH Worker 使用同一唯一 immutable `v0.6.0-rc.4-*` 镜像并保持 healthy；生产仍为 `open-webui / wanglabai:0.5.10 / 3001`
- `Grok 4.2 multi-agent` 当前由 WangH relay 与绕过 WangH 的 New API 直连同时复现相同 `503 Service temporarily unavailable`；该状态属于管理员配置的上游通道，其他 Chat Completions 模型已验证可用
- `v0.6.0-rc.1`、`v0.6.0-rc.2` 与 `v0.6.0-rc.3` 标签保持不可变

## [0.6.0-rc.3] - 2026.08.22

RC.3 修复 RC.2 候选环境中四条用户可见回归：空白新对话提前落库、Workspace 与 Terminal 点击无效、联网搜索链路不可用，以及标题直接复制用户首条提示。该版本继续使用 4 个共享多会话 DSH Worker，不创建“每用户一个 DSH”；用户执行器仍只在文件、Shell 或 Terminal 首次使用时按需创建。

### Added

- 新增浏览器级 DSH 草稿身份。空白页可初始化原生 DSH 界面和模型目录，但不会立即写入 OpenWebUI `chat` 表或左侧对话列表
- 新增草稿 Session 有界回收，超过 TTL 且从未进入 Run 的浏览器草稿会被批量清理；API Session 与已有对话 Session 不受影响
- 新增草稿物化失败补偿。Chat 写入、Session 绑定或首次准入任一阶段失败时，自动清理孤立 Chat 与未绑定 Session
- 新增标题短时同步窗口，等待 DSH 原生 `session/title` 模型结果并更新当前对话、普通侧栏、文件夹列表和置顶列表

### Changed

- Workspace 根路径、项目/对话目录和附件目录统一由 `agent_workspace` 定义；Terminal 连接选择、policy 与 route discovery 统一由 `agent_terminal` 管理，文件、Run 与 DSH 路由不再互相反向导入
- 用户执行 policy 同时下发 `OPEN_TERMINAL_MAX_SESSIONS=4` 与 `AGENT_EXECUTOR_MAX_TERMINALS=4`，UI PTY 和模型工具 PTY 不再沿用 OpenTerminal 的宽松默认值 `16`
- 对话记录改为首次 `session.prompt` 被 WangH 接受时创建；用户显式打开 Workspace 或 Terminal 时也会物化当前草稿，因为这两项操作需要稳定的对话 cwd
- Workspace 与 Terminal 统一回到 DSH 原生右侧 details drawer；中心 Chat、Trajectory 与 composer 保持挂载，不再由 OpenWebUI 伪造无响应按钮或弹窗
- Terminal 使用 OpenTerminal 原生 `mkdir -> cwd -> PTY -> WebSocket` 协议，并使用确定性 PTY id、短期连接租约和断开销毁语义
- 单用户执行并发从 1 调整为 4；全局 64 路准入与 4 个共享 DSH Worker 保持不变，500-1,000 注册用户不会线性增加常驻进程
- DSH 首屏接收当前 OpenWebUI 管理模型 id，模型目录仍只展示管理员启用、连接有效且当前用户可访问的模型
- 重新启用 DSH `session-title-first-prompt-llm`；标题请求沿用当前会话的原生模型协议、路由与 `purpose=session-title` 语义
- DSH 原生 `web_search` 使用管理员授权的搜索模型并经 Run 范围 OpenAI Responses 中继执行；只有上游完成 `web_search_call` 且严格 JSON Schema 返回有效 HTTP(S) 来源时才接受结果

### Fixed

- 删除认证时 executor 预热任务、环境开关和 `/runtime/warmup`，登录、注册、会话查询和空白新对话在代码层面保证不创建用户容器
- 删除无前端调用且与真实 Workspace 文件前缀重名的 `/agents/workspace` 状态入口；两个旧 WangH 路径现在返回明确 `404`，不会回落到 SPA HTML
- 修复访问 `/` 或点击新对话、尚未输入任何内容时就生成一条 `New Chat` 记录的问题
- 修复 Workspace 与 Terminal 图标可见但点击后没有文件抽屉、xterm 或真实后端请求的问题
- 修复候选运行时仍读取旧的每用户并发 `1` 配置，导致用户自己的多个独立任务被错误串行化的问题
- 修复标题由 WangH 截断并复制首条用户文本，且异步原生标题完成后左侧列表不刷新的问题
- 修复空白对话首次模型选择晚于 iframe 启动时落到错误全局模型的问题
- 修复搜索模型经 Anthropic Messages 兼容入口只返回普通 `tool_use`、无法产生真实联网结果的问题；搜索辅助请求与主模型请求继续分别记录用量和计费

### Security

- 草稿 id 必须匹配服务端限定的 `draft-<32 hex>` 形式，并始终绑定当前登录用户；其他用户不能读取、物化或删除该草稿
- Workspace cwd、Terminal context、PTY id、DSH Worker 地址和搜索凭据继续由服务端从已授权 Session 派生，浏览器不能自行选择
- 候选发布仍只滚动 `127.0.0.1:9876`；生产 `3001`、生产卷、生产容器以及既有 `v0.6.0-rc.2` 标签保持不变

### Verification

- Terminal 连接授权选择、统一 Workspace 根、两类 PTY policy 上限和旧入口 tombstone 已加入定向回归
- 后端草稿、模型目录、Workspace、Terminal 与搜索别名定向测试通过
- Python 编译、WebUI 构建、DSH/Terminal 合约测试与 `git diff --check` 纳入 RC.3 门禁
- 候选浏览器验收覆盖空白页不新增对话、首次 Prompt 只新增一条、DSH 原生标题、真实文件抽屉、xterm 生命周期，以及带已完成原生搜索调用和有效来源的“今日马斯克新闻”联网搜索

## [0.6.0-rc.2] - 2026.08.22

RC.2 在不移动或覆盖 `v0.6.0-rc.1` 的前提下，修正 WanglabHarness 的运行时边界与高并发容量模型。DSH 改为少量常驻、多会话共享 Worker；用户隔离执行器只在文件、Shell 或 Terminal 首次使用时创建。该候选以 500–1,000 个注册账号、20+ 日常在线用户为基准，账号、登录和冷对话不会各自启动 DSH 或执行容器。

### Added

- 新增共享 DSH Worker 池与会话级稳定分片；首次分配写入 WangH Session，后续对话、分叉和子 Agent 始终回到同一持久化 Worker
- 新增 DSH 空闲 Agent 驻留回收；仅释放可冷恢复的内存 `AgentHandle`，不删除 Session、历史、Workspace 或左侧对话记录
- 新增活跃执行用户懒执行器：用户首次执行文件、Shell 或 Terminal 操作时创建，其中不运行 DSH；同一用户在活跃期间跨对话复用，cwd 继续按对话或项目严格隔离
- 新增共享 DSH 服务认证、Worker 健康检查、候选滚动保护和会话分片回归测试
- 新增本地 Dispatcher 的持久 lease、取消观察、失败恢复与 64 路全局并发验证

### Changed

- DSH 与执行终端彻底解耦：DSH Worker 持续热加载模型适配器和 Agent runtime，隔离执行器只承载用户 HOME、Workspace、PTY、文件系统与子进程
- 登录和普通模型聊天不再预热用户容器；工具请求按需启动执行器，空闲 30 分钟后回收容器但保留用户数据
- 本地 Dispatcher 默认并发由 4 调整为 64，每用户执行并发仍为 1；20+ 是日常在线基线而非容量上限，容量按活跃 Run 数配置，不按注册账号或对话总数创建进程
- 候选环境使用 4 个多会话 DSH 基线分片；这不是 4 用户上限，500–1,000 个账号共享同一热池，新增账号和冷 Session 只增加持久数据
- DSH 空闲 Agent 默认 10 分钟卸载、每 30 秒扫描；待处理消息、审批、用户问题及运行中或停止中的后台任务均阻止回收
- WangH 系统提示包统一改名为 `@wanglab-ai/wangh-system-prompt`，删除残留的 DeepSeek 产品命名
- 产品模式收敛为 `minimal` 与 `standard` 两个真实 preset；`standard` 在界面显示为“创造模式”，不再保留第三套伪造 Creator runtime

### Fixed

- 修复每用户常驻完整 DSH 导致登录慢、切换模型卡顿、容器数量随用户增长的问题
- 修复 DSH Session 冷恢复与空闲回收竞争时可能发布两个同 ID Agent 的生命周期问题
- 修复共享 Worker 下文件与 Shell 错误落在 DSH 容器本地目录的问题；能力调用现在转发到当前用户的隔离执行器
- 修复同一用户跨对话可以并发占用多个执行槽的问题，同时保留不同用户之间的真实并行
- 修复执行器回收只关闭容器却遗留 PTY、后台进程或终端索引的问题
- 修复模型搜索 relay 在别名模型下丢失管理员模型映射的问题
- 修复模型头像后叠加默认 `W` 标识、选择器重复简介和无效附件图标的问题
- 修复空对话初始化反复加载模型目录、设置和 DSH 壳层导致的首屏闪烁与切换卡顿

### Security

- DSH Worker 不挂载用户 HOME 或 Workspace；每次文件与子进程调用由 WangH 注入服务端签名的用户、会话和 cwd 范围
- 浏览器与模型均不能提交执行器 `userId`、`sessionId`、宿主绝对路径或 Worker 地址；这些身份只由控制面从已授权 Session 派生
- Worker 密钥、运行时密钥、Terminal 凭据和模型连接密钥继续仅保留在服务端与内部网络
- 候选部署仍只监听 `127.0.0.1:9876`，生产 `3001`、生产容器、镜像与数据卷不参与 RC.2 滚动

### Verification

- Dispatcher 以 80 个独立 Run 验证峰值严格为 64；数据库并发测试验证同用户串行、不同用户并行
- Terminal 空闲回收、Runtime 进程树与 PTY 清理测试通过
- DSH Agent Note 格式、双语配对、Markdown 链接与配置目录新鲜度检查通过

## [0.6.0-rc.1] - 2026.08.21

这是在不可变 `0.6.0-preview` 基础上收口的候选发布版本。RC.1 保留 preview 的完整功能边界，并补齐嵌入式空对话入口、候选运行验证和发布元数据；preview 提交与镜像不被覆盖。

### Release

- 将 OpenWebUI 管理模型、DSH 原生目录、reasoning effort、模型头像/能力图标、workspace 右侧抽屉和按需 Terminal 生命周期作为同一条 WanglabHarness 对话主路径发布
- 保留 Chat 与 Trajectory 的中心视图，项目绑定、文件浏览、文件预览和 Terminal 继续由可折叠右侧 details surface 承载
- 候选部署固定使用独立 `wanglabai:0.6.0-rc.1-*` 镜像与 `127.0.0.1:9876`，生产 `open-webui`、`wanglabai:0.5.10`、`3001` 端口和数据卷保持不变

### Verification

- 后端模型/workspace 聚焦测试 `28 passed`
- DSH UI、layout、HMR、模型选择和 workspace/Terminal 定向测试 `58 passed`
- TypeScript、WebUI 构建、`git diff --check` 和 Markdown 链接检查通过
- 候选 `/health` 返回 `200 {"status":true}`；最终浏览器检查继续覆盖模型头像、分组、effort、右侧抽屉和 Terminal lease

## [0.6.0-preview] - 2026.08.21

这是 WanglabHarness 的首个预览版本。聊天主路径由 OpenWebUI 控制面、WangH 多租户编排、DSH 原生 Agent 运行时、隔离 Terminal 和 New API 计费边界共同组成。

### Added

- 引入 DSH 原生对话界面和 Agent loop，统一承载普通对话、trajectory、工具调用、文件操作、分支、队列、断线恢复与 usage 展示
- 新增 OpenAI Chat Completions、OpenAI Responses、Anthropic Messages 与 Gemini GenerateContent 四种 DSH 原生 provider 协议路由
- 新增稳定的 `wanglab-model-<hash>` 托管路由，使 OpenWebUI 模型别名可以安全映射到 DSH provider，同时不向浏览器暴露连接密钥
- 新增 Wanglab 项目管理，包括创建、编辑、归档、恢复、删除、默认模型、默认 Agent preset 和对话项目绑定
- 新增每对话默认工作区；未选择项目时使用 `.wangh/chats/<opaque-chat-id>`，项目对话继续共享 `.projects/<project-id>`
- 新增右上角独立的工作区与 Terminal 图标入口；右侧可折叠抽屉同时承载项目绑定、原生文件浏览和按需交互式终端，不再用弹窗或切换对话主视图
- 新增空对话工作区原子绑定：一次事务同步 OpenWebUI chat、WangH Agent session、项目上下文与确定性 DSH session id，发送首条消息后自动锁定
- 新增按对话确定性 PTY 与短期租约；仅在用户打开 Terminal 时创建，关闭抽屉、断开连接、组件卸载或连接超时都会删除
- 新增每用户、每模型 reasoning 档位记忆；首次使用时只从 DSH 声明的有效档位中随机选择，并优先排除 `off`、`none` 与 `disabled`
- 新增每用户隔离 Agent/Terminal、持久化 HOME、DSH state、workspace、XFS project quota、CPU/内存限制和共享资源池准入
- 新增登录预热、Terminal 策略同步、Agent 容器恢复、运行 lease/heartbeat、取消轮询和过期任务恢复
- 新增 New API request-id 收据关联、provider usage 保存、积分幂等结算与待结算恢复
- 新增候选环境的安全 rollout 和浏览器 E2E 脚本，固定使用 `127.0.0.1:9876` 并验证生产容器、镜像和端口未变化

### Changed

- 模型选择页现在只展示 OpenWebUI 管理员已启用、当前用户有权访问、连接有效且非图片生成的模型，不再扫描或暴露数据库中的全部模型
- 模型选择页按管理员为模型设置的第一个标签合并分组；同属 Claude、China、OpenAI 等标签的模型只显示一个组标题
- 模型简介移到新对话 `Create future here` 标语下方，最长显示两行；选择菜单保持紧凑，完整简介通过原生悬浮信息卡查看
- 模型输入能力改用明确的图片模态 icon 展示，避免与上传附件按钮混淆；模型行不再重复描述文本
- DSH/pi-ai 模型目录成为 reasoning/thinking 档位的唯一权威；WangH 只投影显示名、描述、头像和可见性，不再伪造 `reasoning` 或 `reasoningEfforts`
- 模型协议严格跟随启用连接的 `api_type`；未知非空协议会明确失败，不再静默降级为 Chat Completions
- DSH 会话创建后立即选择 OpenWebUI 当前对话模型，后续模型切换通过真实 `session.selectModel` 提交并持久化
- 模型选择、reasoning 档位和 Agent preset 分离：模型能力由 DSH 目录决定，Preset 固定投影为 Minimal、Standard 与 Creator
- DSH 嵌入页保留 OpenWebUI 顶部导航；工作区入口移至右上角，原生文件视图继续处理浏览、预览和执行结果
- Terminal 生命周期改为每用户复用一个 `default` context；对话和项目隔离由服务端受控 cwd 完成，避免每个对话创建一个常驻终端或用户容器
- 模型目录加载增加按用户、运行时和目标地址的短 TTL 与并发去重，初始化不再为同一页面反复刷新 provider 目录和设置文档
- 新对话不再继承不可见的全局项目选择；从项目页显式进入时仍保留一次性项目意图，普通入口直接使用对话自己的默认工作区
- 外部 `/api/v1/chat/completions`、`/api/v1/responses`、`/api/v1/messages` 与 Gemini 兼容入口继续保留，但不再作为浏览器 DSH 对话的上下文或工具执行主路径
- usage 结构按 uncached input、cache read、cache write、output 与 reasoning 分桶保存；权威费用只来自精确关联的 New API consume log
- Docker 构建上下文排除候选运行数据、备份、依赖目录和 DSH 构建产物，降低误打包运行时数据与本地缓存的风险

### Fixed

- 修复新 DSH 对话先显示 OpenWebUI 模型、加载后又跳到 DSH 全局默认模型的问题
- 修复错误传入通用 `low` 档位导致部分 Claude、GPT 和其他模型拒绝执行并产生空回复的问题
- 修复模型切换接口返回伪成功但没有改变 DSH 会话状态的问题；无效模型现在返回 `model-unavailable`
- 修复模型选择后刷新、恢复或下一次运行仍使用旧模型的问题
- 修复新对话加载时 OpenAI 图标、DSH 品牌图标和默认鲸鱼图标依次闪烁造成的割裂感
- 修复首屏缺少模型身份、简介和头像映射，导致真实 DSH 目录到达前出现错误 icon、空简介或品牌跳变的问题
- 修复透明模型头像下方仍叠加 `W`、其他模型图标与默认对话标志同时显示的问题
- 修复模型回复使用通用品牌头像而不是 OpenWebUI 已配置模型头像的问题
- 修复相同管理员标签在每个模型前重复显示、Claude 模型无法聚合为一组以及模型简介挤出横向滚动条的问题
- 修复图片输入能力显示成回形针附件 icon，用户无法判断其含义的问题
- 修复 reasoning 菜单出现虚构 `default`、首次固定选中错误档位、不同用户或不同模型互相覆盖上次选择的问题
- 修复未选择项目时工作区含义不明确、无法进入项目管理以及已创建对话可能被静默改绑的问题
- 修复一个用户打开多个对话时创建大量 Terminal context 和常驻容器的问题
- 修复 Terminal 创建返回非法响应或浏览器来不及连接时遗留 PTY 的问题；所有失败与超时分支都会清理确定性终端 id
- 修复 DSH workspace bootstrap 可以提交浏览器自选 cwd 或 workspace id 的隔离风险；创建请求现在固定到服务端计算的会话目录
- 修复未知协议、失效连接、隐藏模型和未授权模型可能进入 DSH 目录或被错误回退的问题
- 修复 provider token、cache token 与 reasoning token 在部分兼容响应中重复统计或被当作本地权威账单的问题

### Security

- DSH scoped proxy 对 session、workspace、文件路径、模型与 preset 进行聊天所有权和租户范围校验
- 模型连接密钥仅在服务端生成的短期运行配置和认证 relay 中使用，不进入浏览器模型目录或持久化 transcript
- 默认工作区使用不可逆 chat id 摘要，拒绝路径穿越与符号链接逃逸；项目工作区只接受服务端绑定的项目 id
- Terminal WebSocket 只接受当前用户、当前 chat 和当前租约；浏览器只能看到 scoped WebSocket/关闭路径，无法选择其他 cwd、context 或 PTY id
- 工作区改绑只接受当前用户拥有且未归档、未删除的项目，并在首个 Agent run 后拒绝变更，防止执行中途改变文件边界
- Agent 容器保持非 privileged 且不挂载 Docker socket；控制面只向候选 Terminal 策略下发受限镜像、配额和资源限制
- 候选 rollout 对 Compose 项目名、服务集、端口、卷、Terminal namespace、生产镜像和生产端口执行 fail-closed 校验

### Removed

- 移除 OpenWebUI 旧 Agent panel、第二套聊天消息/工具主路径和无效的 `session.selectModel` 兼容成功分支
- 移除旧 Functions、Tools、Prompts、Skills、Retrieval、Pyodide、Code Interpreter 和重复 Terminal 连接管理入口
- 移除由模型页字段猜测 DSH reasoning 档位、按模型家族猜测协议以及为未知模型注入默认思考等级的逻辑
- 移除 Navbar 中重复的全局 `ProjectSelector` 和对话时反复回流的项目选择状态；工作区绑定统一进入右侧抽屉
- 移除已废弃的检索加载器、旧工具路由和不再可达的前端组件，减少重复能力与运行时冲突

### Verification

- 后端单元测试：272 项通过；模型创建/选择回归组新增覆盖后为 42 项通过
- DSH conversation 与 primitives 测试：101 项通过；DSH host 构建与 TypeScript 类型检查通过
- agent-runtime 资源准入测试：5 项通过
- OpenWebUI 生产构建通过；前端工具测试 15 项通过
- 候选运行态 RPC 通过：DSH 模型目录、reasoning 档位、头像、真实模型切换持久化、对话 workspace cwd 与 Terminal 文件读写
- 候选浏览器 E2E：4 个场景通过（23 秒）；候选 Terminal 控制面最终仅保留每用户一个 `default` context
- `git diff --check`、翻译 JSON 解析与核心 Python Black 检查通过

## [0.5.10] - 2026.08.11

### Fixed

- 修复暂停后持续输出的问题，以及对延迟相关的一些问题进行了优化

## [0.5.9] - 2026.07.02

### Added

- 文件处理增加进度展示
- 支持更多类型文件的解析与预览

### Fixed

- 修正部分图片生成结果未正确保存，导致无法查看或下载的问题
- 修正部分复杂对话中模型回复中断的问题
- 修正部分文件解析状态不同步的问题
- 修正部分附件在聊天中预览和下载不稳定的问题

## [0.5.8] - 2026.06.29

### Added

- 长对话新增刻度导航，可快速定位并跳转到对应消息

## [0.5.7] - 2026.05.28

### Added

- 数学公式支持点击复制
- 复杂回复的展示和复制体验更好

### Changed

- 优化回答排版、公式显示和富文本输入体验
- 优化删除消息、归档对话、手机侧边栏滑动和对话列表拖拽体验
- 优化中文提示和启动加载速度

### Fixed

- 修正部分图片生成结果未保存到服务器的问题

## [0.5.6] - 2026.05.12

### Changed

- 优化聊天滚动体验，减少流式回复结束后页面位置不稳定的问题
- 增强 URL 与头像内容校验，降低异常链接和异常图片数据带来的风险

## [0.5.5] - 2026.05.11

### Changed

- 优化聊天滚动与流式 Markdown 渲染，减少流式结束后滚动位置和最终渲染不同步的问题
- 增强 provider SSE 错误可见性，上游流式错误会直接返回到前端

### Removed

- 移除残留文案与无效说明

## [0.5.4] - 2026.05.10

### Changed

- OpenAI Responses、Claude Message、Google Gemini 使用原生搜索工具
- 支持 Deepseek v4 系列模型

## [0.5.3.1] - 2026.04.01

### Added

- 设置-界面中新增「代码块自动换行」开关，开启后长代码行自动折行显示，无需横向滚动

## [0.5.3] - 2026.03.26

### Added

- 右上角增加 查看更新 与 对话高级设置 按钮

### Changed

- 输入框新增右上角展开 / 收起按钮
- 展开状态下新增换行提示，会根据当前设置动态显示换行快捷键
- 优化输入框展开与收起时的过渡动画，使切换更平滑自然

## [0.5.2.1] - 2026.03.25

### Changed

- 将 Token 相关表述统一调整为词元

## [0.5.2] - 2026.03.24

### Added

- 新增响应耗时摘要，可查看首字时间、总用时与总成本

### Changed

- 用户可在设置-界面中控制自动生成标签、追问与标签按钮的显示
- 复制回答内容时会自动移除引用标记，阅读时仍保留引用展示
- 优化设置页与连接配置页在宽屏下的行悬停反馈，更容易确认当前正在操作的项目
- 数据库迁移，提高高负载情况下的加载速度

### Fixed

- 修正部分 DOCX 文档解析不完整的问题，增加额外解析兜底，提升内容提取完整性
- 修正上下文预算未准确统计附件 Token 的问题，减少文件注入后超出上下文窗口的情况
- 修正聊天响应在流式、中断与续写场景下的耗时统计不完整问题

### Removed

- 移除回复区域的 Regenerate 菜单，统一改为直接使用重新生成按钮
- 移除部分冗余的聊天界面开关与旧图标组件

## [0.5.1] - 2026.03.20

### Added

- 新增图片连续编辑功能， 可以在对话中连续编辑图片，不会丢失原画面

### Fixed

- 修正图片没有正确的下载到本地数据库的问题。现在可以在“设置-数据-文件”查看本地数据库的文件

## [0.5.0] - 2026.03.18

### Added

- 新增订阅与积分系统数据结构
- 新增订阅与积分可视化界面，用户设置页、管理员用户页与账单页可查看订阅状态、到期时间、剩余时间、下次更新与更新间隔
- 新增更完整的订阅状态展示

### Changed

- 补全订阅、积分、账单相关的中英文翻译，并统一页面文案用词

### Fixed

- 修正展示逻辑与多语言文案不一致问题

## [0.4.2] - 2026.03.17

### Removed

- 移除无用的验证功能组件

## [0.4.1] - 2026.03.16

### Fixed

- 修正中文场景下错误的英文描述

## [0.4.0] - 2026.03.16

### Added

- 模型上下文预算系统：文件注入后自动截断超出上下文窗口的内容
- Token 指示器：输入区域显示当前上下文使用百分比，鼠标悬停显示详细信息

### Changed

- 发送按钮始终显示，无输入时灰色禁用

### Removed

- 移除了多余的功能组件
- 移除了临时对话功能
- 移除了过期的链接

## [0.3.3] - 2026.03.15

### Added

- 支持模型聚合展示（如 Gemini 3.1 聚合 Flash / Pro / 思考等级）

## [0.3.2] - 2026.03.13

### Changed

- 模型思考模式单独保存
- 版本更新弹窗改为对所有用户展示，首次登录新版本时自动显示

### Removed

- 移除设置界面中的部分多余展示

## [0.3.1] - 2026.03.12

### Changed

- 增加下拉页面模型的模态能力显示

## [0.3.0] - 2026.03.11

### Changed

- 新增文件导航与更多文件预览能力，增强聊天中文件查看与处理体验
- 优化终端连接与切换逻辑，减少重复连接和异常关闭提示

## [0.2.1] - 2026.03.09

### Fixed

- 修复聊天中图片上传与普通文件上传的权限/能力误绑定问题

## [0.2.0] - 2026.03.08

### Changed

- 聊天输入框中将模型的齿轮入口替换为思考级别下拉框，支持直接查看并切换当前思考模式
- 新增思考级别选择组件，统一展示 `Instant / Low / Medium / High / Max`，并在不同语言下提供对应描述

### Fixed

- 修复会话导航重置后思考档位残留问题，统一在重置时恢复为 `instant`

## [0.1.1] - 2026.03.07

### Removed

- 移除搜索弹窗中的"开始新对话"等 Actions 区域，避免中文输入法回车误触发新对话
- 移除 Playground 功能及全部相关页面和组件
- 移除 Her 主题模式及相关样式代码

## [0.1.0] - 2026.03.06

### Changed

- 删除多余的无用组件
- 修正外部更新链接

### Fixed

- 默认 HTTP Client Read Buffer 调整为 4MB，替代原先的 64KB 默认值，避免图片过大的 Chunking Error
