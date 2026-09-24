# @deepseek-ai/dsh-client-ui-conversation

嵌入模式的完全访问选择与通用设置复用同一个宿主确认组件，包括风险勾选和中英双语操作。请求、响应和取消均限定到发起对话；导航或对话进入运行状态会取消待确认请求。独立 DSH 保留原生弹窗。参见[权限决策](../../../.agents/notes/implemented/bug-fix/2026-09-13-conversation-permission-switch.md)。

[English](README.md) | 中文

阅读滚动每个动画帧合并采样一次，并在 `scrollend` 时立即结算；待采样的阅读动作暂停自动跟随底部。分页锚点通过命中测试与有序行的二分查找定位，避免每次滚动测量全部历史。浏览器支持时，至少 1 MiB 的文件使用独立上传 Worker，取消会终止请求并释放 Blob URL；小文件保留异步 XHR/fetch。上传卡片仅在整数百分比或阶段变化时发布状态。HTML 预览的脚本与下载在无同源权限的沙箱中执行。

权限选择器使用 `session.setPermission` 和已有确认弹窗，标签跟随已提交的投影；回复进行时禁用切换。嵌入式浏览器终端归属于创建它的对话，即使项目文件共享，导航后的重连仍保留原所有者。终端面板的关闭按钮释放当前对话的标签页；面板顶部仅显示所选文件夹名称，独立对话不显示内部目录路径。详见[权限生命周期决策](../../../.agents/notes/implemented/bug-fix/2026-09-13-conversation-permission-switch.md)。

会话领域：骨架（标题栏／标签页／编辑器／空状态）、聊天视图（分组步骤摘要流、流式尾部隔离与轮次状态）、编辑器 dock（已结算费用刷新）、输入区 dock（队列行加 todo 计划条）、详情壳层，以及按 scope 寻址的 ConversationController。工具展示属于 [`ui-tool`](../ui-tool/README.md)。

文件预览保留现有图标、Markdown 大纲、文件引用及选中文字引用。目录按展开加载，按会话缓存，并丢弃过期刷新结果。选择或拖放文件夹保留多级路径，一次拖放只写入一个目标目录。文件改动弹窗按文件汇总已加载历史中的原生 diff、可识别的写入及编辑调用（包括嵌套调用），并展示成功的手动保存。仅在弹窗打开时收集历史，复用共用差异渲染器，并保留查看原始工具操作的入口。手动比较记录与输入框草稿分开保存在浏览器中，按用户和会话隔离，最多保留 20 条、合计 256 KiB；超过 64 KiB 的比较仅保留路径和保存时间。这些记录比较编辑器原文与保存内容，不是服务端审计日志。上传和手动编辑会刷新文件树；任意 Shell 改动需手动刷新。浏览器文件收集与目录缓存适配 [DSH-better-sidebar 代码](SIDEBAR_LICENSE.md)。

弹窗的「比较文件」标签页读取当前嵌入式工作区中已授权的两个文件，比较提取的文本或单元格值，不比较文档排版和图片。关闭弹窗、修改输入或切换会话会取消请求。界面最多展示 5,000 行差异，增删统计保留完整数量。独立会话和管理员只读查看不提供这项嵌入式操作。[执行器说明](../../../../open-terminal/README.md#file-comparison)定义文件限制和进程取消行为。

宿主预览消息桥按会话、工作区、路径、附件标识及原始字节摘要复用 DOCX、PPTX 转换结果。每种格式最多保留六份结果和 16 MiB，并合并相同转换请求，最多同时运行两个转换。替换嵌入页面或重新绑定会话会清除保留结果，过期任务完成后不能重新填入缓存。缓存中的 DOCX 图片缓冲区在跨页面传递后仍可复用。

页面隐藏时暂停显示计时器，恢复可见后依据权威时间戳更新。该行为仅影响用时及重试倒计时标签；生成、结算和计费独立继续。

消息定位栏最多采样 50 个已加载轮次，同时预览提问和最后回复，不显示分页箭头或内部滚动条。向上滚动到已加载历史的开头附近时，复用锚定分页补载更早消息并保留阅读位置；挂载或向下滚动不请求历史。紧凑柱子悬停时逐级放大，预览保持在输入框上方并在移动端隐藏。IntersectionObserver 跟踪阅读位置，不在滚动时扫描消息布局。它读取现有会话窗口，不影响模型上下文和缓存。参见[消息定位决策](../../../.agents/notes/implemented/feature/2026-09-10-message-navigation-rail.md)及[上游许可](LICENSE.message-rail)。

定位栏预览最宽为 240px，并随定位栏旁的可用空间收窄。拖动侧栏时，嵌入页面保持拖动开始时的宽度，定位栏暂停几何与阅读位置观察。松开或取消拖动后，统一恢复自适应布局和阅读锚点。

嵌入模式通过同源宿主消息桥采用 OpenWebUI 的显示偏好。代码换行通过统一的串行用户设置写入与通用设置双向同步；折叠和详情展开保留单项选择。插槽 Hook 更新已挂载内容而不重建会话。参见[宿主偏好决策](../../../.agents/notes/implemented/bug-fix/2026-08-06-host-backed-web-preferences.md)。

已完成的助手代码块提供保存和取消。保存调用原生 `session.editAssistantText`，保留原消息位置、时间与已计费用量；发生冲突时保留草稿。只读查看不提供编辑器。在单条助手消息内划选正文时，同时复制 Markdown／TeX 和包含原生 MathML 的语义化 HTML；代码选区按原文复制。富文本不包含渲染控件和主题颜色，并保留 Office 字体下的竖直范数定界符，不改变平行关系。公式导入取决于接收端的 Office 版本。采用 MIT 许可的[消息复制适配](MESSAGE_COPY_LICENSE.md)只注册一个可释放的复制监听器，不在渲染时观察或扫描对话。

对话正文列保持透明，让自定义背景连续显示。会话根容器统一提供浅色或深色遮罩；代码块、菜单和输入框保留各自的语义底色。

压缩（compaction）在检查点自身的消息流位置渲染为一行折叠标记，不替换其上方的 transcript（文本记录）。自动压缩使用「上下文已压缩」标题。每个已加载对应 `compaction/summary` 事件的完成标记都会显示被替换条目数量和估算 token 数量，并可点击展开摘要。手动 `/compact` 开始时显示为运行中的 `compact` 行；成功结算后，其显式摘要事件引用会在保持同一 React key 的前提下把该命令折叠进检查点行。完成的检查点静止时保留上下文压缩（context compaction）图标，仅在悬停或键盘聚焦时将其替换为收起／展开指示图标。输入被拒绝、没有可压缩历史、取消和失败时仍使用通用命令行及处理器撰写的文本。配对绝不依赖相邻关系，因为压缩运行期间可能注入持久上下文。面向模型的带框检查点载荷绝不渲染；被引用的 `compaction/summary` 事件位于已加载窗口之外时，检查点仍然可见但不可展开。

常驻会话壳会跨无会话与会话状态切换而保留。没有当前会话时，它会锁定消息操作，并让整张虚线编辑器卡片成为根作用域 `conversation.hero.workspace` Workspace picker 的入口；textarea 保持只读且支持键盘操作。Hero 前方的标记是独立的根作用域 `conversation.hero.brand.mark` slot，未被占用时回退到鱼形标记。独立 DSH 客户端可以打开选中的 Session；WangH 嵌入模式则重定向 Host 拥有的空白 Session，并在第一条 Prompt 被接受前保持 New Chat Hero。根组件始终拥有同一个滚动容器与 Hero／编辑器子树；首个会话到达时，彼此独立的严格会话页头和主体 outlet 只填入各自区域，因此 Workspace picker、滚动主体、编辑器 seat 与 textarea 都保留原有 React 和 DOM identity。空白会话与活跃会话渲染相同的输入区主体；InputHub 则在 Workspace 切换间携带草稿，并将草稿镜像到会话 store。活跃阶段，嵌入式顶层对话显示 Host 投影的标题，其他会话显示 DSH 原生标题；fork 谱系仍保留为会话数据，不投影到标题栏。其下滚动容器（`data-conversation-scroll`）承载流动排版的各视图与 sticky 编辑器栈（统计 dock＋输入区 dock＋输入栏）。该滚动容器无条件预留自己的滚动条槽，选用编辑器 overlay 的视图也仍把它保留为滚动容器，因此无论对话记录是否滚动、无论展示哪个视图标签，输入卡片都保持同一个横向位置（[决策](../../../.agents/notes/implemented/bug-fix/2026-08-04-composer-tab-gutter-reservation.md)）。textarea 上的滚轮会链式处理：限高草稿先在本地滚动，到达边缘后再转交给该宿主。只有 Safari 会在原生编辑缩短草稿并留下陈旧软换行溢出时执行绘制前恢复；草稿增长、程序化更新与其他浏览器都不会为这项恢复读取布局（[决策](../../../.agents/notes/implemented/bug-fix/2026-08-13-safari-textarea-soft-wrap-reflow.md)）。

别的插件可以经 `ctx.conversation.blocks` 让某个会话的编辑器变为惰性：它设置一个携带自己本地化理由的 block，输入栏就渲染同一个禁用的 textarea，并把该理由作为 placeholder——复用无 Workspace 时的那套姿态。推送方向是约束而非偏好：知道某会话发不出消息的插件（ui-model-selection，在没有适配器服务其路由时）本就依赖本包，因此本包读不到它们。模型 seat 是 block 唯一保留可用的控件——这份约定里的每个 block 都靠选模型来解除，把它一起锁上会让编辑器索要它自己拦下的那件事。block 只是提示性设计；无论客户端禁用了什么，宿主都会拒绝一个它无法路由的提示词。两者同时成立时以无 Workspace 姿态为准，因为选 Workspace 是更靠前的前提。

视图环是一个 slot：严格会话主体注册在 `children` 表中声明会话作用域的 `'conversation.view'` 列表，并通过自身的 renderSlot share 渲染活跃配置项（`only: <active id>`）；视图标签页则从注册选项（`id`／`order`／`label`）投影而来。聊天视图是该包自身的配置项；ui-trajectory 等插件通过 `ctx.slots.register` 贡献标签页，每个视图负责自己的 chrome。

Code Mode 子调用更新每个动画帧最多发布一次；根调用和最终结果立即发布。没有变化的工具投影保留节点与 Location 对象引用。

Chat 业务行是彼此独立的注册表贡献，不是封闭的内建联合。Client 插件通过 declaration merging 增加类型化 `ChatNodeDataMap` key，在 `ctx.conversationEvents` 上注册 `ConversationNodeDefinition`，再向 `conversation.chat.node` 注册匹配的 keyed renderer；它无须修改会话 fold 或中央 renderer switch。稳定事件 id、append/prepend 回放、Location data 与 renderer 约束见 [Conversation Node 实操手册](../../../docs/cookbook/adding-a-conversation-node.md)。

会话页头会在标题旁渲染会话作用域的 `'conversation.session.header.actions'` 列表，并在最右侧渲染独立的 `'conversation.session.header.utilities'` 列表。会话上下文和谱系控件保留在 `actions` 中；可选的会话工具不会改变它们的顺序或位置。编辑器链的 currency 包含当前对话 `session`；ui-subagent 会选取 one-shot 或 parent 不可用的已寻址会话，并按原因显示只读文案，而普通 InputBar 会让所有已寻址 child 仅保留 Send，因为继续执行服务不公开逐 Activation 取消操作，`session.cancel` 也会绕过其所有权。

已记录的非用户消息渲染为默认折叠的展开项，标题栏先给出运行时为该消息投影出的角色——注入为 `运行环境`，召回为 `跨会话召回`——其后是该投影从持久来源读出的生产者名称，因此读者无需展开即可区分 skill（技能）目录、工作区指令文件与被召回的会话。引用其他会话的直接消息在持久顺序中位于其召回行之前。Chat 快照只从紧随其后的带来源召回中关联准确标签，因此既能保留多词标题，也不会把一条召回的标签带到后续直接消息上。召回使用聊天气泡图标，其他上下文保留文档图标；来源未提供生产者名称时只显示角色。输入框与用户气泡中的引用使用同一种行内语言：聊天气泡、文件或文件夹图标加业务色文字，不嵌套胶囊容器。与已认领的 slash command 相同，输入框引用会把完整展示文本保留在透明 textarea 中，再用对齐的 backdrop 提供颜色和开头的领域图标；宽度、换行、选择区与光标位置均由原生文本度量决定。occurrence 范围仍为序列化与边界整段删除保留结构身份，在范围内部编辑则会把剩余字符转为普通文本。会话草稿镜像会存储每个 occurrence 的剪贴板投影，因此在 occurrence 表缺失的情况下重新挂载时，会恢复可解析的规范引用文本，而不是仅供显示的标签。共享的 `DisclosureRow` 原子组件让该上下文界面与消息流中的其他紧凑行保持相同几何，同时保留上下文语义：展开内容区的高度会随内容自适应，最大为 141px，超出后滚动，且不会合成工具状态或摘要（[历史展开项决策](../../../.agents/notes/archived/feature/2026-07-30-web-context-injection-disclosure.md)、[生产者标签决策](../../../.agents/notes/implemented/feature/2026-08-04-web-context-source-and-steer-marks.md)）。该内容区按生产方在持久来源上声明的形态渲染：`instructions` 在正文之上列出它对账过的文件，`catalog` 列出来源记录的条目而非面向模型的正文，其余取值——未声明、本版本不认识、或字段不可用——一律渲染 opaque 内容区，即按真实换行展示面向模型的文本，并把剩余来源字段列出。opaque 不是兜底剩余物而是有文档的默认：恢复的、fork 的、外部写入的日志，无论其生产方是否挂载在此处，都必须渲染得出来。持久或待处理的 steering（中途引导）气泡沿用用户气泡的呈现，不加任何装饰；transcript 中唯一的 steering 信号是它出现在轮次中途的位置。

Think 行默认保持折叠，并在不展开思维链的情况下暴露实时推理（reasoning）吞吐：当推理块是流式输出尾部时，摘要从结算后的首行切换到最新的非空行，其单行滚动区会随每个 delta 追到行内末端。展开该行会移除移动摘要，让完整推理进入普通页面流，因此页面阅读不会与内部跟随器争夺滚动；结算后恢复左对齐的稳定首行摘要（[决策](../../../.agents/notes/implemented/feature/2026-08-02-web-thinking-tail-scroll.md)）。

聊天视图保留工具的消息流位置，但委托其展示。排序后的 `tool-call` 节点通过 `conversation.chat.node` 分发；详情通过 `conversation.details.tool` 传递当前调用。Web bundle 注册 [`ui-tool`](../ui-tool/README.md) 来展示运行时投影的递归工具树，Details 保留原始结果回退。页头在右侧打开 Files，在底部打开 Terminal。`openFile` 按会话 cwd 解析相对路径，“在文件夹中显示”把所在目录保留在会话 store。Files 将文件树放在左侧、查看器放在右侧，为操作预留空间并省略长文件名。代码和文本直接进入 CodeMirror，提供保存状态、自动换行开关及 Mod-S；Markdown 和 HTML 提供预览／源码标签，只有请求源码时才初始化编辑器。保存使用限定范围的 executor。PDF 和图片使用浏览器查看器，PPTX 和 DOCX 通过 WangH 按需转换。预览读取上限为 20 MiB；DOCX 将图片缓冲区与净化后的 HTML 分开传输，切换文件时释放 Blob URL。读取和保存错误留在 Files 中展示。

在 WangH 嵌入模式中，空白 DSH Session 不对应 OpenWebUI 对话记录。输入框选择现有 OpenWebUI 文件夹，或使用服务端派生私有根目录的**无文件夹**。文件夹、对话分组和 Project 选择共用宿主目录。侧栏和对话选择器的文件夹标题右侧加号打开同一个宿主创建弹窗，选择器没有结果时也保留入口。弹窗从主目录开始，支持选择多层父目录、创建和取消；打开或取消不会创建内容。选择器通过注入回调发送同源且限定当前对话与会话的消息，绑定锁定时不能创建。宿主名称、父级 ID 和完整路径标签通过共用目录同步，无需重连运行时；已有目录根路径及旧 Project 绑定保持稳定。绑定等待运行时接纳后才完成选择，首次提交前保留 Hero 和 `/` URL。删除当前文件夹会清除选择，关闭其 Files、Terminal 面板，并打开不绑定文件夹的新草稿；已取消或被取代的绑定不能将其恢复。每条被接纳的 Prompt 都通知父页面更新对话最近活动时间，只有首条会实体化对话。[嵌入决策](../../../.agents/notes/implemented/feature/2026-08-21-wangh-embedded-conversation-controls.md)负责持久化与隔离，[对话状态决策](../../../.agents/notes/implemented/bug-fix/2026-09-12-embedded-conversation-state.md)负责文件夹与交互同步。

嵌入式 Files 工具栏及其拖放区域直接上传到资源管理器当前显示的目录，不添加输入框附件。Host 经既有 Terminal Workspace 网关流式转发 multipart 内容，校验该 chat 的服务端派生根目录，再刷新同一目录。Composer 上传则先进入用户私有缓存，不创建聊天、Session 或 Executor。持久化草稿元数据包含缓存标识和文件名；预览复用现有查看器，不展示目录树和保存动作。移除只删除所属用户的缓存条目，不删除 Workspace 文件。发送时，缓存附件经普通上传及配额路径复制到当前对话目录，重试复用已提交的目标，再将完整文件引用序列化到草稿之前。Host 成功接纳后清空本次卡片；拒绝时保留。仅含文件的草稿可发送，斜杠命令拒绝普通附件并保留草稿。

Workspace 和输入框上传立即显示按实际字节计算的百分比进度圈。输入框进度卡与已有附件共用附件栏，Workspace 进度仍显示在资源管理器中。传输达到 100% 时保持上传状态；服务器返回成功后移除进度卡片，显示正常附件或目录文件，不增加单独的处理阶段。取消停止排队或进行中的传输；失败卡片提供重试与移除。同时执行两项传输，各自保留开始时的目标目录。浏览器和宿主都限制单个文件不超过 512 MiB，宿主同时检查物理空间和 Workspace 配额。会话切换取消待处理工作，输入框在传输结束前阻止提交。长文本转换沿用当前登录用户的通用设置：默认开启，字符数阈值可调，默认值为 1024。设置变更立即同步到常驻输入框；关闭转换或未超过阈值时，在当前选区直接粘贴。暂存文件的草稿元数据仅保留行数与摘要；“按文本粘贴”在悬浮或聚焦时替换附件卡片内的行数，读取所属用户的附件并在当前草稿选区还原，不再触发自动转换。附件卡片不将文件名插入可编辑文本；主动引用文件使用简短标签，提交和复制仍保留准确路径。[暂存决策](../../../.agents/notes/implemented/feature/2026-09-09-composer-attachment-staging.md)负责缓存保留与提交，[文件卡片决策](../../../.agents/notes/implemented/feature/2026-09-08-composer-file-cards.md)负责规范引用。未绑定工作区的对话使用私有 `.wangh/chats/<hash>` 目录，选定 Workspace 后使用既有配额账本。

同一打开的面板、会话和工作区根目录最多缓存八个文件、32 MiB 原始内容。成功写入、上传批次结束、工具改动和主动刷新会使缓存失效。刷新当前文件保留已挂载的编辑器与未保存文本；目录请求复用进行中的请求和已缓存层级。从桌面拖入后未松手又拖回桌面，会清除上传提示且不创建上传；文档退出、取消和指针返回都释放拖拽状态。

在 WangH 嵌入模式中，“拓展”在 Work 的 Goal 和 Market 前分别提供子代理、工作流开关；Chat 仅列出搜索。开关复用现有菜单控件，仅在打开菜单时读取工具目录。每个委派开关保留另一个开关的选择和普通工具。两者使用中性标签和菜单侧边的双语悬浮说明；子代理说明提醒并行模型任务可能快速增加费用。选择立即反馈，保存失败时恢复原值。Goal 插入 `/goal`，由用户补充并发送。切换会话或模式会清除菜单缓存，已保存的选择来自 `tool.list`。Chat 不可调用复杂 Skill 或子代理。

嵌入式 Market 由 OpenWebUI 管理，只在打开时加载。选择内置 Skill 后展示按语言显示的用途、输入、产物和任务示例。点击示例会在所选文件夹中新建未发送的 Work 草稿，待该草稿成为当前会话后再插入命令和可编辑文本。原对话、草稿和附件继续保存。桥接校验来源、origin 和 Session，准备失败或迟到响应不能修改其他对话。发送后由已有 Skill pre-step 加载指令，其 `skill-invocation` 上下文采用 Skill 图标，并按语言显示“已加载技能”。

Market 的能力页对照 Chat 与 Work。自动能力使用固定勾选，不可关闭。手动勾选复用现有复选框，保存当前用户的默认值，包括 Chat 搜索，以及 Work 子代理、工作流和持续 Goal。页面显示保存状态，不同选项独立提交；切换账号时取消旧请求并重新读取。修改应用于新对话和主动模式选择；重新打开或重连对话保留该对话已记录的选择。保存默认值不会启动任务或创建目标。保存失败保留原值并显示可重试的错误。Fetch 排在 Search 之前，二者使用不同图标；最后一行为持续 Goal，在 Chat 中不可用。

嵌入式文件行和预览工具栏链接到当前用户所拥有会话的原始文件下载接口。文件预览失败或超过预览大小限制后仍可下载，不使用预览中截断的缓冲区。浏览器下载管理器接收附件文件名，Host 和私有 Executor 执行与 Files 相同的工作目录路径校验。

Workspace Files 把文件树放在左侧，预览或编辑器放在右侧。Details 宽度和内部分隔条都保留上次位置；指针和键盘调整直接改变现有布局。资源管理器在同一 Session 与 Workspace 根目录内缓存目录列表，并缓存可见树的计算结果，支持面包屑导航、文件夹展开、筛选、上传、新建目录、重命名和可恢复回收。删除当前目录使用同一个回收操作；Workspace 根目录不提供此操作。关闭文件预览与关闭面板使用独立动作。会话重新绑定时丢弃旧操作结果，并在上传批次发送下一份文件前停止该批次。新的嵌入式 Session 默认选择 Files 详情视图，但不会自动打开面板。工具入口同时校验当前可见 Session 与当前注入的 Host 绑定，再执行待处理的打开请求。返回已访问的 Session 时使用它自己的预览和工具动作，包括导航期间提出的打开请求。子会话视图在该 Host 绑定下保留自己的面板动作；已有会话保存的视图偏好仍然有效。

聊天流会将跨重试轮次连续出现的模型重试节点投影为一个稳定的弱化状态行，并用最新一次尝试更新该行；每个重试事件仍保留在运行时快照与会话日志中。前端倒计时以客户端收到事件的时刻为计划延迟的起点，避免 Host 与浏览器的时钟偏差；剩余时间向上取整到秒，且下限为 1 秒。最近一次尚未完成的重试会显示从左到右的文字渐变动画。后续轮次事实用于区分已开始的尝试与在退避期间取消的尝试，Host 的 running 位只控制实时动画；随后该行会显示静态的已完成或已取消标签。normal 策略行显示有限重试上限；always 策略行显示 `∞`。激活该行会显示最近一次重试的精确延迟和失败消息。客户端运行时会在相应重试节点到达前移除每个失败步骤的流式输出尾部；后续某次尝试成功后，该状态仍保持可见。未进入重试的终态失败会在其轮次边界渲染为持久的内联状态，展示适合显示的持久消息与可选错误码，但不会提供 Host 无法兑现的操作；AUTH 文案绝不会回显提供方给出的凭据片段。

审批通过本包声明的链条接管编辑器：`ApprovalPanel` 注册为按选择器路由的 `'conversation.composer'` 配置项（ui-user-questions 模式），在审批等待未决期间取代 InputBar 占据编辑器（琥珀色条、理由标题、来自运行中调用参数的配对命令行、一次性的拒绝／允许）。`contract/slots.ts` 中的 `PendingApproval` 领域面在运行时 `PendingWait` 载体之上拥有 wire 编码——带审计关联的 `ApprovalResponsePayload` 值；广播的 `approval/resolved` 帧使等待落定并恢复编辑器。运行时 manager 会将所有审批或问题等待通过 `SessionSummary.pendingInteraction` 投影出来，未实例化的会话也不例外；`ui-workspace` 负责其侧边栏呈现。未决等待完全离开消息流：问题（ui-user-questions）与审批（ApprovalPanel）都经编辑器接管作答，不再保留只读占位卡。编辑器底行的 Access 席位挂载 `PermissionSelect`，由 host 计算的 `permissions` 投影经标准工具包 `useProjection` 供数（key 缺席即隐藏 chip）；chip 打开 Menu 原语下拉，其中内建预设名称随当前语言展示，自定义名称由服务端提供。选择通过注入的 `setPermission` 回调提交；关闭存活终端前使用共用确认弹窗。`danger-full-access` 在中文界面显示为「完全访问」，英文界面显示为 `Full access`，先打开已有的 Modal 风险确认，同时说明终端清理。用户勾选确认项前启用按钮始终不可用；取消、Escape、关闭按钮与点击遮罩都不会提交更改。

`TodoDock` 以 `order: 0` 占用 `'conversation.input.dock'` 列表 slot（位于 Goal 与 Queue 之前），作为计划条读取 host 计算的 `todos` 投影（当前计划：其后没有更晚 `turn/start` 的最近一次 `todo/write`）并渲染 `TodoPanel`。面板接收纯列表，列表为空时自我隐藏；列表非空时默认折叠，表头显示标题及以 `·` 连接的各状态计数（如 `1 已完成 · 2 进行中 · 1 待处理`，省略零计数）。dock adapter 拥有 selection，因此面板保持为 props 的纯函数。输入区 composer 链隐藏的一切也会隐藏整个 dock。`todo_write` 工具行属于 [`ui-tool`](../ui-tool/README.md)。

`QueueDock` 是 `order: 20` 的末端 input-dock 条目。队列为空时隐藏；只有一个待处理项时直接渲染该行；存在两个或更多待处理项时，默认收起为 `"<n> 条排队消息"` 表头，其按钮可展开或收起完整列表。表头暴露 `aria-expanded` 和 `aria-controls`；展开后的列表以 180px 为高度上限，并可滚动。存在进行中的编辑或变更时，列表行会保持可见；队列清空后，下一次出现队列时会恢复默认收起状态。普通会话中的每条可见行仍是单行预览，并提供针对精确单次入队项的编辑、删除和严格 steering 操作；已寻址 subagent 则保留只读行，因为其继续执行传输不提供 Queue 变更。如果严格 steering 输给已关闭的窗口，原单次入队项会留在 Queue 中正常投递；如果驱动器已经认领该项，正常投递就已开始。这两种已收敛的竞态都不显示失败，传输和未知错误仍会显示。

Host 带 placement 的 `session/queue` 快照也会携带待处理 steering。QueueDock 会将其过滤掉，ChatView 则把它投影为会话流末尾带复制操作的用户样式气泡；非用户来源的 next-step 项（注入上下文）改以 `context` placement 广播，领取前不在任何界面渲染。与所有用户样式气泡一样，这里不显示 fork。Host 会等携带该 steering 的持久 `user/message` 进入 mux 流之后再退役 steering。客户端运行时接纳该实时事件时，会在发布快照前退役第一个匹配的当前 steering 单次入队项；历史事件无法隐藏后来复用同一 `MessageId` 的单次入队项。气泡交接时因而不会产生空档或重复，会立即从持久节点恢复复制操作与时钟——steering 气泡与 user 气泡一样不带分支操作（[决策](../../../.agents/notes/implemented/simplification/2026-08-06-user-bubbles-drop-the-branch-action.md)）——并能在重连后从同一权威恢复。

键盘消息提交会根据所寻址会话的运行状态和 steering 能力解析投递方式。空闲时，Enter 和 Cmd/Ctrl+Enter 都执行普通 Queue 发送。主会话运行期间，由 Host settings 支撑的 `ui-conversation.busyEnter` General Settings 偏好会把普通 Enter 分配为 `Queue`（默认值）或 `Steer`，Cmd/Ctrl+Enter 则执行另一种行为；本地 settings 提供方将其存入 `$DSH_HOME/settings.yaml`，因此该选择会跟随同一个用户 home 跨越 Web 端口。Shift+Enter 仍然换行。草稿为空时，Cmd/Ctrl+Enter 改为按 FIFO 顺序把仍在排队的消息全部插话进运行中的轮次（把 dock 的逐条严格 steer 操作应用于整个队列）；空草稿 + 普通 Enter 仍是无操作。这个整队列手势可用时，文本框 placeholder 会提示该手势；owner 提供的 placeholder 仍然优先。已寻址 subagent 即使正在运行，也会让这两个手势都使用其仅支持 Queue 的继续执行传输。支持 steering 的轮次运行期间，发送按钮同样遵循 `ui-conversation.busyEnter`；已寻址 subagent 仍使用 Queue。Composer Steer 复用现有尽力而为的 `session.prompt(mode: 'steer')` 约定：如果当前 next-step 窗口在接纳前关闭，AgentLoop 会把消息接纳为下一条唤醒 Queue 轮次，不显示失败，也不会丢失草稿事务。该持久化边界由[Host settings 支撑的偏好决策](../../../.agents/notes/implemented/bug-fix/2026-08-06-host-backed-web-preferences.md)拥有。

逐会话 UI 状态中的选择与活跃视图位于已声明的聊天 store（`stores.ts` `createChatStore`）中；InputHub 拥有输入区状态机，并将草稿镜像到该 store 以便持久化。apply 将同一个 store handle 传给严格限定于会话的子树、聊天视图和详情注册，因此每个会话内共享一个实例，框架拥有其生命周期。组件保持纯粹：框架标准工具包提供 `useSession`／`sessionId`、全局 `useSessions`／`useWorkspaces`，以及输入状态机的 `useInput`／`inputActions`；store 表层与 inject factory 提供其余状态和回调。

图片经粘贴和对话区域内拖放进入。限定区域的拖拽监听器忽略文本拖拽、Workspace 面板及其他目标已处理的事件，`DropOverlay` 始终位于该区域内。锁定或忙碌的输入框显示禁用遮罩并拒绝拖放。两种手势共用一条对宿主 `imageLimits` 投影的加入预检（数量、单图字节、总字节）：会突破上限的加入整批拒收，立刻弹出点名上限的横幅，完全不进入附件栏。仍然到达的宿主侧拒绝按 `attachment-error` 原因映射为产品文案（`image-labels.ts` 的 `attachmentErrorText`）；用户无法解决的原因折叠为一条带原因码的发送失败文案，非附件错误码保留开发者可读的原文加错误码。已附加的图片在每条发送路径上都是提交信封的一部分：斜杠命令提交要么消费它们（声明 `images` 的 claim 经 hub 的 `commandImages` 管道序列化图片、传给 `claim.submit`，仅在成功 outcome 后清除并释放），要么以 `command.imagesUnsupported` 通知拒绝整个提交，草稿与图片原样保留。命令不能消费文字却遗留图片。

输入栏为 `'conversation.input.plan'`（位于本地 access 模式控件右侧）和 `'conversation.input.model'`（渲染在 pending 指示器与发送／停止控件之前）声明会话作用域的单实例 seat，并为 overlay、dock、left 和 right 输入扩展声明列表 slot。各功能包拥有相应控件及其状态；ui-conversation 提供放置位置、`locked` owner prop 和标准 slot share。前置加号按钮是 Command launcher，而非附件入口：它要求当前会话的 `InputTriggerController` 基于 textarea 当前 selection，只打开 `/` trigger 的 `command` source，同时 ui-input-trigger 既有的 `MenuView` 仍是唯一的浮层菜单与 pick 路径。不引入 File 行、file input、上传协议或第二套菜单组件。当 `plan` 投影的有效目标为 plan mode 时，InputBar 将文本框 placeholder 切换为 plan 任务措辞，经本包注册的 `conversation` locale 命名空间（`placeholder.plan` / `hint.plan` 键）本地化，并与已认领 `/plan` 命令的提示逐字共用同一份文案（经标准套件 `useProjection` 读取的 host 折叠值；owner 提供的 placeholder 优先）。另一个会话视图活跃时，待处理的 composer 接管仍保持挂载，使被阻塞的 agent（智能体）仍能收到回答；没有待处理交互时，活跃会话的 composer 归 Chat 所有。composer bar slot 本身为 `session-maybe`：没有当前会话时，同一个 bar 会让消息操作保持不可交互（machine face 均缺席、`disabled` owner prop），整张虚线卡片可经指针打开现有 Workspace picker，只读 textarea 也可通过 Enter 或 Space 打开。禁用控件会把指针事件交给卡片，卡片也会拦下 `pointerdown`，避免已打开 picker 的外点关闭与重新打开发生竞态。它不会换入一棵平行树，因此选择 Workspace 时 textarea DOM 不会被销毁；严格会话作用域的控件 seat 在会话存在之前保持为空。

已完成轮次使用镜像 desktop 的用量和用时浮层。文本轮次展示当时记录的模型与思考等级，旧消息通过持久请求头补齐，不随流式 token 重扫历史。图片轮次展示已保存的模型、质量和比例，隐藏缓存和文本 token 明细；历史参数缺失时不使用当前选择冒充。用量读取 Host 确认的完整 New API token 汇总，包含托管搜索内部的请求，并展示已记录花费，不带货币符号。完整回执优先，即使原生估计量更大；待结算或不完整时保留原生用量。Host 读取嵌套的缓存写入明细，并遵循 New API 标明的用量口径：Anthropic 输入不含缓存读取和写入，OpenAI 输入包含两者；不按模型名称推断统计口径。缓存命中率使用缓存读取量除以全部输入量，按请求 ID 去重，排除标题与标签生成。已接纳的编辑替换后续显示统计；尚未确认轮次的排队请求不能覆盖先前回执。这些数据复用现有账单请求，不增加上游查询。

独立运行的会话和仅有费用回执的历史轮次仍使用原生用量。输入总量能够完整核对时，缺省缓存字段按零计入；提供方明确报告的总量更大时，缺省字段仍保持未知。必要用量缺失或请求生命周期不完整时仍显示未记录。用时展示耗时、首字延迟、速度、顶层工具次数、累计工具耗时、失败及未完成次数，内建工具名称按语言显示。首字延迟从第一步开始计至首个非空文本、思考或工具增量；不足一分钟时以小数秒保留毫秒精度。其他耗时显示为本地化的分秒格式，不足一分钟时显示整数秒。输入区下方展示整段对话的紧凑用量、缓存、耗时和已确认费用，并限制结算轮询。嵌入模式的累计 token 与账单使用相同的认证用户及对话范围，保留停止、被替换的请求和元数据费用，不包含从分支继承的历史。回执计数缺失时显示未记录，不套用原生分支总量。空白草稿不请求账单。

生成期间，非空草稿显示发送按钮，并遵循选定的排队／引导偏好；空草稿显示停止按钮。键盘发送保留 OpenWebUI 的 Ctrl+Enter 偏好及输入法保护。

上下文占用率渲染为 composer 尾部的 ContextMeter：模型座位之后的一枚 14px 占用圆环，由 `contextPressure` 供数，仅当分子与路由容量都已知时才渲染；点击弹出的面板把「已用百分比」标题与 `~已用 / 容量` 数字，与来自 `contextBreakdown` 投影、带 `~` 前缀的启发式组成明细行（系统提示词、工具、对话消息）及分色分段进度条并列。圆环与标题读取 `projectedTokens`——把提供方样本沿此后表层的增减推进到当下——因此压缩会立刻反映出来，而不必再等一整轮；组成明细行仍是纯启发式，因此加起来依然不等于标题数字（[原理](../../llm/token-meter/README.md)）。已有投影可用时，同一面板还显示估算剩余容量、提供方最近报告的输入数量，以及上次压缩估算释放的 token 数。这些诊断不发起模型请求，也不计算费用。占用率是刻意为之的近似值：分子与容量是两个相互独立的「后写覆盖」投影字段，并非同一次请求的原子观测。

`src/client/` 按领域组织。`contract/` 是 slot 声明、组合 props 与跨领域类型的共享表层；`skeleton/`、`chat/`、`input/`、`queue/` 和 `settings/` 保持内部实现，`apply.ts` 是它们的组装点。`/client` 导出表层只包含 loader entry、service class 和 contract 类型；组件与 store factory 经 slot 注册抵达页面。

完成的一轮会物化一个有序的 `turn-tail` Conversation Node。它由引擎维护的 `TurnLocation` 提供收尾 Assistant 和 Turn data；renderer 在该 Node 的 IconActions 之前渲染 `conversation.chat.turnTail` chain，并派发包含 Turn、收尾 seq 和 `openFile` 的 `TurnTailOwnerProps`。本包只拥有空位；`@deepseek-ai/dsh-client-ui-deliverables` 把改写工具的 `locations` 累积到 Turn data，并拥有产物行、chip 上限和文案，因此把该插件从 cordis.yml 中组合掉即可关闭该交互面，空位以零成本渲染为空。收尾正文经由同一个开关参与其中：chat 视图向可选的 `chatFileMentions` service（ctx.get；由同一插件提供）索取收尾消息的行内代码词表，并把结果接进 MarkdownText 的 `fileMentions` seam——service 缺席时正文保持死文本。

普通输入文本在浏览器支持时使用原生 `field-sizing: content`，由一个限制高度的 textarea 负责滚动。带装饰的草稿与不支持该 CSS 功能的浏览器保留对齐的镜像和背景层。程序移动光标时可以测量隐藏镜像；普通文本的日常输入不对镜像排版。展开与收起使用 WanglabAI 0.5.10 的角标、300ms 高度过渡和本地化换行提示，保留 textarea、草稿、附件和 Session。展开高度上限为 400px 或视口一半，减少动态效果偏好会禁用过渡。OpenWebUI 的 Ctrl+Enter 设置与主题、字号通过同一宿主偏好消息更新；启用时 Enter 换行，Ctrl/Cmd+Enter 执行普通发送，手机触摸键盘的 Enter 保留换行行为。Assistant Definition 通过 Step 数据发布等待、思考、回复、工具及等待完成阶段。文本块结束不代表 Agent 结束，后者仍由运行时的权威完成状态决定。

Workspace 文件行和查看器标题使用共享文件类别图标。编辑器高亮 JavaScript／TypeScript、JSX／TSX、JSON、HTML、Markdown 和 Python，按页面主题使用 VS Code Light+／Dark+ 配色；其他 UTF-8 文件仍可按文本编辑，大文件跳过语法解析。保存通过限定范围的 executor 写入，取消只恢复最近保存的内容而不发起写入。保存请求期间禁用这两个操作，保存失败后保留草稿。HTML 提供预览／源码标签与全屏控件。`srcDoc` iframe 在不透明沙箱内允许运行脚本，不开放同源访问；本地相对资源不会通过应用的已认证源解析。

内建 `/compact` 的结果在命令行与输入区提示中按当前语言翻译。仅含文本的历史结果共用同一组中英文字典，持久化的命令与提供方原文不被改写。

WangH 仅为最近一条普通用户消息提供原位编辑，编辑区只含输入框、取消和发送按钮。发送后在同一个 OpenWebUI 对话中替换这一轮内容，保留对话 id、标题、文件夹、附件和底部输入框草稿。替代 Prompt 接纳成功后，WangH 才发布准备好的原生历史；拒绝时保留原历史与编辑内容。常驻 iframe 订阅替代会话，不刷新页面。明确点击分支才创建独立对话。详见[消息替换决策](../../../.agents/notes/implemented/feature/2026-09-09-inline-message-replacement.md)。

发送后立即以已提交气泡显示修改内容和正在发送状态，并隐藏其后的旧回复、工具结果及生成内容，更早轮次保持可见。接纳失败时恢复隐藏内容、编辑器与草稿；接纳成功后由新会话提供生成状态，包括图片生成。宿主在侧栏导航前，为明确创建的分支分配递增编号的标题。

已发送文件附件在用户消息气泡上方纵向排列，每行显示文件类别图标和省略后的文件名，预览和复制保留日志中的完整路径。原位编辑使用相同列表；正文中的文件引用和由元数据确认的会话引用仍留在原文位置。

导入的文档附件复用同一列表，保留原文件名并使用既有 OpenWebUI 预览桥接。已保存的提取正文以折叠的“文件内容”行展示，使用共享文件类别图标。历史用户图片使用原生图片附件，助手图片沿用绘图 relay 的文件链接。[历史导入决策](../../../.agents/notes/implemented/feature/2026-09-11-native-image-conversation-continuation.md)规定源数据保留、运行时读取及文件关联。

嵌入式上下文浮层在右上角复用 DSH 轨迹视图的向内收拢压缩图标。点击后收起浮层，并使用共享的居中弹窗确认，保持用量面板高度不变。只有确认后才提交 `/compact`；取消时焦点返回用量圆环，提交期间阻止重复命令，命令被拒绝时弹窗保留并显示本地化的重试提示。生成期间禁用压缩。`contextPressure` 提供有效数据时，浮层显示最近一次成功压缩的前后近似占用。[Work 交互决策](../../../.agents/notes/implemented/architecture/2026-09-09-work-orchestration-and-market-drafts.md)管理模式默认值、草稿交接和上下文预警阈值。

嵌入界面设置默认使用排队发送和标准对话显示。选择 Ctrl/Cmd+Enter 发送时，Ctrl/Cmd+Shift+Enter 执行另一种繁忙行为；否则 Ctrl/Cmd+Enter 执行另一种行为。偏好通过宿主按用户同步，不写入 Worker 全局设置。

管理员查看器复用原生对话、轮次工具、压缩展示、用量和文件预览。只读嵌入保留“对话”和“检查”标签，可从检查页返回对话。标题由宿主展示；嵌入页面的标题操作、输入框、审批操作、上传区域、消息编辑和分支入口保持隐藏。文件导航只提供读取，不注入写入和引用回调。宿主独立于界面控件执行权限校验。参见[查看器决策](../../../.agents/notes/implemented/bug-fix/2026-09-13-native-admin-inspection.md)。

文档代码预览使用 Host 保存的用户级 `renderCodeBlocks` 偏好，默认关闭。已完成回复将该值传给共用 Markdown 渲染器；单块预览与源码切换始终保留原文用于复制和编辑。支持格式与限制见 [ui-primitives](../ui-primitives/README.md#document-code-previews)。

文件工具栏通过一个“上传附件”菜单分别打开文件和文件夹选择器。选择文件夹保留相对路径和当前目标目录，两种选择共用既有上传准入、进度、取消和权限校验。输入框键盘处理不拦截 Host 的导航与删除对话快捷键，包括 Shift+Escape 和 Ctrl/Cmd+Shift+Backspace/Delete。

## 模型体验

预览导航和上下文显示不调用模型。文件与目录引用使用输入框的当前选区，焦点移到文件区后仍保留该位置；没有有效选区时才追加到草稿末尾。选中文字的引用紧随文件引用插入，光标随后移到插入内容之后。只有发送草稿后，这些普通用户输入才记入日志并进入模型上下文。

保存助手代码只记录文本修正，不调用模型。仍保留在模型历史中的消息采用修改后文本，已压缩的内容不会重新进入该历史。原始 token 用量与工具结果保持不变。

#### KV Cache 影响

预览和显示操作不改变请求前缀。已发送的文件引用与其他用户输入一样影响前缀。保存对现存历史的修正会从该消息开始改变请求前缀；复制与未保存编辑没有影响。

## 已知限制与暂缓事项

- **紧凑过程显示**：保留最终回答，通过已完成过程的展开控件恢复工具与思考内容。历史分页不完整时保持展开。
- **已结算费用**：待结算回执按 1、2、4、5 秒的有界退避重试，每次响应恢复全部可见轮次费用。编辑轮次替换后续显示费用，权威对话总额仍保留全部回执。缺少回执时显示待结算或不可用。
- **详情面板导航仍不完整**：文件与工具结果路径共用原生右侧面板，Terminal 则使用独立的底部 Dock；尚无 Input/Output/Metadata 切换、Prev/Next 步进或 trajectory 深链接。
- **assistant 逐消息分页是预留 slot**：设计中已有图稿，尚未实现。已结束轮次将操作放在最后一条可见的文本、思考或图片回复下。纯思考输出即使处于精简过程模式也会展开，并支持复制；没有回复内容的轮次仍提供已记录用量和用时。轮次中间的叙述和运行中轮次不带操作栏。除非该消息同时也是已完成轮次的最后一个 transcript 节点，否则分支保持禁用；启用后，它会 fork 到该轮次末尾，在 client 端递增继承标题并打开子会话。fork 或改名失败时源会话保持选中（[决策](../../../.agents/notes/implemented/bug-fix/2026-08-02-message-fork-actions-require-completed-turn-tail.md)）。
- **已消费的 steering 消息不可编辑**：轮次前编辑仅限最近一轮的普通用户消息。待处理队列项继续使用既有队列编辑操作。
- **others 工具行的闪光图标是手绘近似版本**：无法在本地导出设计字形的矢量几何；等到存在精确导出后再将其提升到 ui-primitives。
- **审批面板的「始终允许此类」暂缓**：持久授权需要授权存储设计；今天只能回答允许一次／拒绝。
- **TodoPanel 将过长条目截成单行省略号**：figma 条没有换行或展开入口，完整文本无法在行内读完。
- **Queue 编辑仅支持文本**：包含非文本块的行仍显示扁平化预览，但由于内联编辑器无法保留这些块，其编辑控件会被禁用。文本行进入编辑模式后，删除和严格 steering 操作会被保存和取消取代；Enter 保存，Escape 取消。
- **Queue 严格 steering 会保留完整消息**：agent 运行期间，steering 操作会以原子方式把所寻址的 Queue 单次入队项转移到当前 next-step 窗口。包含混合内容的行仍可使用此操作，因为它会转发不可变消息，而非文本投影。带 placement 的 Host 快照会在会话流末尾渲染待处理 steering，直到已消费的 `user/message` 折叠进持久 transcript（文本记录），因此立即展示、重连和回放共享同一个线性权威。
