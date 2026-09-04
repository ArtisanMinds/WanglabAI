# Agent Note: WangH 嵌入式对话控件

Status: implemented

[English](2026-08-21-wangh-embedded-conversation-controls.md) | 中文

## 问题

WanglabHarness 将 DSH Web 对话嵌入 OpenWebUI，但两个产品此前同时初始化并管理相互重叠的模型、workspace 和 Terminal 控件。浏览器可能在选定模型到达前依次短暂显示 OpenAI、WangH 与 DSH 兜底标识。模型选择器可能暴露 OpenWebUI 管理员未启用的 DSH 原生模型或数据库发现模型，为每个模型重复显示同一个管理员标签，并展示精确适配器不支持的猜测推理等级。

workspace 所有权也分散在 OpenWebUI 项目选择器与 DSH 对话界面之间。用户无法判断未选择项目表示没有文件系统、全局文件夹还是对话文件夹。以模态框打开项目控件还会取代对话，而不是作为工作界面存在。把每个 chat 都视作一个 Terminal context 会增加长期运行状态，尽管 WangH 已经隔离用户，并能通过服务端管理的 cwd 严格限制每项操作。

Chat Completions、Responses、Messages 与 Gemini 端点的提供方托管搜索响应各不相同。让 DSH 工具经过这些托管响应格式，会使搜索依赖所选模型协议，并让一个协议的正常模型回复因缺少另一个协议预期的结果块而失败。

## 决策

### 宿主投影的模型目录

在嵌入式 WangH 对话中，OpenWebUI 管理员管理、已启用、经过访问控制的模型名册是完整可见集合。宿主为每个可见模型同步一条不透明 DSH 路由，并且只投影显示名、简介、模型图标、输入模态和第一个管理员标签。浏览器将相同标签的模型合并到一个可见分组，并在悬浮卡片中显示简介，不在选择行中重复简介。图片能力使用图片标识，不使用附件操作标识。

一条 OpenWebUI 连接只选择一种原生 API，并以 OpenCode 风格的 `models` 映射保存模型；映射键是精确的上游模型 id，值包含 `name` 和可选 `family` 等展示元数据。推理等级绝不会改选另一个上游 id。原有 `model_ids` 分号列表仍可读取，保证现有连接继续路由；管理员保存编辑后的连接时只写入结构化映射，新建连接界面也不再提供 `mix_think`。

精确模型的推理等级 id、标签、顺序、简介、默认值和校验仍以 DSH 为真源。WangH 按用户和 OpenWebUI 模型 id 保存上次接受的等级。没有已保存值或 profile 默认值时，适配器使用该精确模型由 DSH 声明的最低启用等级；它不根据模型名称推断，也不创建虚构的 `default` 等级。已保存但不再声明的值会在选择前被丢弃。

初始 HTML 在 DSH 客户端启动前包含选定模型的身份、简介、精确图标和经过权限过滤的图标映射。目录在真实模型切换后刷新这些值。浏览器会为目录 revision 与客户端 revision 相同的所有新对话控制器复用一次解析后的管理员目录；目录刷新与同步仍使用短时有界缓存，并按用户和运行时合并并发请求。因此页面导航不会重复 JSON 解析和昂贵的提供方发现，同时仍能快速看到管理员变更。

Command 启动器只包含以命令作为主要界面的操作。`model` 与 `permission` 由输入栏的专用控件负责，`feedback` 由嵌入宿主负责，因此启动器省略这三项。输入栏控件继续调用同一套 DSH 模型选择与权限操作，所以移除重复发现条目不会产生第二条状态路径。

### 对话模式与 Skill

嵌入式产品把 DSH 原生的 `minimal` 和 `standard` 组装投影为 Chat 与 Work。Chat 提供精简的能力目录，包括对话、Web 搜索与抓取、文件、用于运行代码和命令的持久 Shell 以及上下文压缩。Work 提供完整的 WangH Agent 能力目录，包括计划、目标、后台任务、委派、文档工作和工作流。两种模式都默认关闭已安装 Skill 和可选扩展；原生 Shell、文件读取、图片读取、文件搜索、Skill 加载与用户交互能力保持启用，但不显示为扩展开关。选择其他模型只改变会话的模型路由和推理选择，不会重建任一组装。

对话能力控件名为 Skill，并使用 DSH 原生 Skill 图标。它在打开时读取一次原生 Skill 与工具目录：已安装 Skill 仍逐项显示，可选的联网、代码、后台任务、子代理、文档和工作流工具则按组显示。持久 Shell 与 preset 的基础文件系统仍是原生能力，不伪装成 Skill。选择内置 Chat 或 Work 时只由 DSH 应用一次关闭扩展的默认值；WangH 不会在切换后重复调用 `tool.list` 与 `tool.select`。只有 Custom 模式会覆盖其保存的 Skill 与工具选择。

自定义模式是用户所有、用户命名并基于 Chat 或 Work 的配置，不是第三种随附组装，也不是 Skill 控件。WangH 在每位用户自己的设置中保存模式名称、默认模式、基础模式以及已选 Skill 和工具 id。模式名册只投影当前用户的条目。选择自定义模式时会挂载其原生基础模式并重新应用已保存的选择，之后成功的选择会更新该模式。该机制不会创建自定义模式目录、每模式进程，也不会修改共享 preset。

### 对话所有的 workspace

即使没有选择 OpenWebUI 项目，每个 chat 也有 workspace。默认根目录是 `.wangh/chats/<hash>`，其中服务端把已认证用户 id 与 chat id 一起哈希；选择自有项目后则使用该项目共享的 `.projects/<project-id>` 根目录。右侧详情抽屉包含当前绑定、文件系统浏览器和项目管理链接。嵌入 frame 无法并排容纳 DSH 的中栏与详情栏最小宽度时，已打开的抽屉会按首选宽度覆盖对话右侧，且宽度不超过 frame；DSH 独立运行时仍保留三栏让步行为。普通新 chat 会清除继承的全局项目选择；从项目页明确导航仍保留为一次性意图。

空白浏览器路由使用一个短期 DSH session id，不插入 OpenWebUI chat 记录。只有第一条被接受的 prompt 才会原子插入该记录并绑定已有 DSH session。Workspace 与 Terminal 使用草稿 session 的服务端生成根目录，不创建侧栏记录：Workspace 立即打开抽屉，并在后台执行幂等绑定请求；Terminal 则等待有效 PTY 租约。嵌入 bootstrap 只会在 prompt 的 JSON-RPC 响应包含 `accepted: true` 后报告 prompt 已准入；父页面仅接受来自当前同源 frame 的该事件，随后替换 URL 并刷新侧栏。

只有尚无 Agent run 的 chat 可以更换项目。一个数据库事务同时更新 OpenWebUI chat、WangH Agent session、项目上下文快照和确定性 DSH session id。第一条消息之后，选择器会锁定。浏览器 RPC 不能提交任意 cwd 或 DSH workspace id：代理会把创建和文件操作重写到服务端计算的根目录。

文件资源管理器通过 chat 作用域的同源路由支持文件选择与拖拽上传。WangH 经既有 Terminal workspace gateway 携带当前 DSH Session 身份流式转发 multipart 请求，只接受当前根目录或其后代作为目标，并在上传完成后刷新选定目录。返回的 workspace 相对路径会作为文件引用插入当前输入框，因此用户无需再次描述位置，下一次模型请求就能读取上传文件。未绑定项目的对话使用各自的 `.wangh/chats/<hash>` 目录，不进入项目计量；绑定项目后的上传继续使用既有存储账本与配额。

### 按需租约 Terminal

顶部栏分别提供 workspace 和 Terminal 图标按钮。Workspace 打开右侧详情抽屉；Terminal 打开底部 Dock，随后才请求 PTY。服务端复用用户现有的 `default` 运行时 context，根据用户和 workspace 推导一个有界 PTY 槽位，应用当前对话范围内的 cwd，再创建或重连该槽位。

浏览器只接收限定范围的租约、WebSocket 和关闭路径。折叠 Dock 会保留已挂载的 xterm 与 PTY；关闭标签、超出每用户四槽上限而被淘汰、frame 卸载或创建响应无效时才释放。返回仍在缓存的 workspace 会恢复标签和滚动记录，不会创建另一个 DSH 进程或用户 executor。

### 原生 Web 搜索中继

WangH 保留 DSH 原生 `web_search` 与 `web_fetch` 工具。所选模型 adapter 会用该模型原生的 Chat Completions、Responses、Messages 或 Gemini 请求编码工具 schema，实际执行保持提供方中立：`web_search` 调用 Wanglab MCP 搜索提供方，`web_fetch` 调用 DSH HTTP 抓取提供方。两者都不会启动第二次模型请求，也不会把一个模型家族的托管搜索结果当成另一个家族的结果解析。

签名 run 身份会根据当前 Agent run 授权搜索。搜索与抓取以有界查询数、响应大小和截止时间返回 DSH 工具结果；正常模型请求则继续通过管理员授权连接和自身原生协议，不受改写。共享的 DSH 时间上下文每分钟刷新一次，使所有适配器都能取得当前日期和时区，而不需要为每个模型家族重建系统提示词。

### 权威对话计费

通过提供方 request id 关联的 New API 消费记录是 WangH 对话计费的唯一金额来源。提供方响应结束时，中继持久化一条 pending 收据，然后在 New API 最短提交延迟后唤醒共享批量对账器；周期性数据库扫描仍负责进程重启后的恢复。每个请求都不会创建自己的查询任务，提供方报告的价格或 token 估算也绝不会结算为费用。

宿主把嵌入式 DSH session 解析到 OpenWebUI chat id，并汇总该用户和 chat 所有 Agent run 中已确认的收据，包括保存在另一个 DSH session 下的 run。最新 run 提供本轮总额；标题和标签生成只计入对话累计。run 或收据仍处于 pending 状态时，响应会携带已确认的本轮与对话累计金额，只有尚无收据完成结算时才使用零。浏览器的会话级存储会把每次观察到的本轮金额固定到对应已完成回复的 `Cost` 指标，输入区底栏只显示整段对话累计。共享加载器会在累计 token 用量变化时刷新，并且即使生成仍在继续也会限制结算轮询次数。

### 与现有决策的关系

此集成不取代关于建议性 [LLM 目录](../architecture/2026-07-15-llm-model-catalog-and-acp-selection.md)、[Web session 模型选择器](2026-07-24-web-session-model-selector.md)、[pi-ai 每模型推理声明](2026-08-08-pi-ai-per-model-reasoning-declarations.md)、[workspace 输入区选择器](2026-08-07-workspace-picker-composer-entry.md)或[持久 PTY](2026-07-16-persistent-pty-sessions.md)的决策。这些机制仍是 DSH 原生约定。本记录描述范围更窄的 OpenWebUI 嵌入策略，以及把这些机制投影到 WanglabHarness 的服务端边界。

## 考虑过的替代方案

**暴露数据库或 DSH 原生目录中的所有模型。** 已否决，因为发现不等于管理员授权。这会重新引入隐藏、禁用、连接失效或租户无权访问的模型，并使 OpenWebUI 模型页失去可信度。

**根据模型名称或 OpenWebUI 元数据猜测推理等级。** 已否决，因为 Claude、GPT、Gemini、DeepSeek 和私有兼容端点具有不同的精确词汇。只有选定的 DSH 适配器能校验协议值。

**把能力控件命名为 Custom，或把 Custom 作为第三种组装交付。** 已否决，因为 Skill 与工具选择改变单个对话的能力，而自定义模式是可命名、可复用的保存结果。混淆两者会让模型切换或能力开关看起来像运行时重建，并错误地赋予用户配置进程级所有权。

**保留全局项目选择器或用模态框打开 workspace 管理。** 已否决，因为 workspace 是对话执行上下文。右侧抽屉让文件和 Terminal 能与 transcript（文本记录）并列显示，而空 chat 原子绑定可防止运行中途切换目录。

**为每个 chat 或项目创建一个持久 Terminal context。** 已否决，因为用户隔离已属于 WangH 运行时 context，文件系统隔离则属于限定范围的 cwd。每 chat context 会增加容器、恢复状态和清理工作，却不会加强路径边界。

**随每个对话启动 PTY。** 已否决，因为多数 chat 永远不使用交互式 Terminal。按需租约会移除空闲 shell，并使关闭或断开成为有界清理事件。

**为每个模型家族使用提供方托管搜索。** 已否决，因为托管搜索结果块随协议和网关变化，会把工具执行耦合到所选模型，并可能增加一次额外计费的模型请求。中立 DSH 工具可用于所有原生 adapter。

**从提供方答案正文提取 URL。** 已否决，因为普通正文不是搜索结果协议。Responses 路径同时要求原生搜索已完成且来源文档通过 schema 验证，因此普通模型答案无法让 DSH 工具报告成功。

**根据 token 估算费用或把费用限定在一个 DSH session。** 已否决，因为只有 New API 知道从上游账户实际扣除的金额，而一个 OpenWebUI 对话可能跨越多个 Agent run 或 DSH session。任一做法都会显示未经确认的价格，或在正常续接时重置可见累计值。

## 验证

后端测试固定管理员专属模型投影、结构化与旧式连接模型解析、首标签元数据、精确等级保留与按用户记忆、确定性 workspace 和 Terminal id、仅由 prompt 触发的草稿物化、草稿状态下的工具访问、空 chat 原子绑定、对话根目录 multipart 上传、首个 run 后锁定、Terminal 先设置 cwd 再创建的顺序、无效创建响应后的清理、时间上下文组装，以及提供方中立搜索注册。原生中继测试固定 Chat Completions、Responses、Anthropic Messages 与 Gemini 的载荷恒等性，包括适配器拥有的缓存、推理、metadata、工具和 replay 字段。提供方测试固定有界 MCP 搜索和 HTTP 抓取结果。客户端测试固定解析后目录复用、过期 effort 替换、合并模型分组、悬浮简介、图片能力标识、不发送物化事件的 Workspace 与 Terminal 访问、workspace 绑定、文件选择与拖拽上传、插入文件引用、底部 Dock Terminal 连接、本轮 Cost 与对话累计的展示位置、折叠后保活和显式标签释放。类型检查、GUI 测试、构建后 Web 回放、OpenWebUI Svelte 检查、生产构建和独立候选浏览器运行覆盖组合后的界面。

模式测试固定每用户名册与默认值隔离、Chat/Work 基础模式映射、命名自定义模式的创建与删除、自定义 Skill 和工具选择的保存与重放、两种内置模式默认关闭已安装 Skill 和可选扩展、二者不同的可用目录，以及切换模式时清除旧自定义限制并保留隐藏的原生核心工具。

计费测试固定首轮零金额展示、结算期间保留已确认值、跨多个 run 和 session 的 chat 累计、本轮排除元数据费用、按事件合并唤醒批量对账、用量驱动的客户端刷新以及有界轮询。

## 后果

从首次嵌入绘制到模型回复，选定模型身份保持稳定；选择器反映管理员在 OpenWebUI 其他位置管理的同一模型名册。推理行为遵循精确 DSH 能力，同时保留每个用户最后一次有效选择。即使打开过 Workspace 或 Terminal，放弃的空白页面也不会留下侧栏 chat 记录，其短期 DSH session 会在配置的 TTL 后被清理。每个已物化对话都有清晰的文件系统根目录，项目选择是显式的，并在执行开始后不可变；文件和 Terminal 与 Chat、Trajectory 并列存在。共享运行时维持一个用户 context，而四个有界租约 PTY 槽位防止 Terminal 数量无限增长。Web 搜索与抓取无需辅助模型轮次即可生成 DSH 原生工具结果。短时目录缓存可能让刚保存的管理员变更最多延迟配置的数秒；正常重新打开或强制重试随后会读取变更。

Chat 在不携带 Work 编排 schema 的情况下仍可完成普通工作，Custom 则复用这两种已挂载组装，不会增加 DSH 进程。用户启用可选能力前，其 schema 不占用模型上下文；Work 与 Chat 的区别是提供更宽的目录，而不是默认注入全部能力。管理员移除某项能力后，自定义模式中保存的 Skill 或工具 id 可能失效；DSH 会明确拒绝该选择，而不会静默替换为另一项能力。

用户会在每条回复的运行指标旁看到该轮已确认金额，并在输入区下方看到一项对话累计金额，同时提供方 telemetry 不会被转换为账单。提供方响应刚结束时，在 New API 发布消费记录前仍可能标记为正在更新；这段时间会继续显示已确认金额。
