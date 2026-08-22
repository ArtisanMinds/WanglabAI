# Agent Note: WangH 嵌入式对话控件

Status: implemented

[English](2026-08-21-wangh-embedded-conversation-controls.md) | 中文

## 问题

WanglabHarness 将 DSH Web 对话嵌入 OpenWebUI，但两个产品此前同时初始化并管理相互重叠的模型、workspace 和 Terminal 控件。浏览器可能在选定模型到达前依次短暂显示 OpenAI、WangH 与 DSH 兜底标识。模型选择器可能暴露 OpenWebUI 管理员未启用的 DSH 原生模型或数据库发现模型，为每个模型重复显示同一个管理员标签，并展示精确适配器不支持的猜测推理等级。

workspace 所有权也分散在 OpenWebUI 项目选择器与 DSH 对话界面之间。用户无法判断未选择项目表示没有文件系统、全局文件夹还是对话文件夹。以模态框打开项目控件还会取代对话，而不是作为工作界面存在。把每个 chat 都视作一个 Terminal context 会增加长期运行状态，尽管 WangH 已经隔离用户，并能通过服务端管理的 cwd 严格限制每项操作。

## 决策

### 宿主投影的模型目录

在嵌入式 WangH 对话中，OpenWebUI 管理员管理、已启用、经过访问控制的模型名册是完整可见集合。宿主为每个可见模型同步一条不透明 DSH 路由，并且只投影显示名、简介、模型图标、输入模态和第一个管理员标签。浏览器将相同标签的模型合并到一个可见分组，并在悬浮卡片中显示简介，不在选择行中重复简介。图片能力使用图片标识，不使用附件操作标识。

精确模型的推理等级 id、标签、顺序、简介、默认值和校验仍以 DSH 为真源。WangH 按用户和 OpenWebUI 模型 id 保存上次显式选择的等级。首次选择模型时，从 DSH 声明的等级中随机选择；只要存在启用等级，就排除 `off`、`none` 和 `disabled`，且不创建虚构的 `default` 等级。已保存但不再声明的值会在选择前被丢弃。

初始 HTML 在 DSH 客户端启动前包含选定模型的身份、简介、精确图标和经过权限过滤的图标映射。目录在真实模型切换后刷新这些值。目录刷新与同步使用短时有界缓存，并按用户和运行时合并并发请求，因此页面导航不会重复昂贵的提供方发现，同时仍能快速看到管理员变更。

### 对话所有的 workspace

即使没有选择 OpenWebUI 项目，每个 chat 也有 workspace。默认根目录是服务端生成的 `.wangh/chats` 下不透明路径；选择自有项目后则使用该项目共享的 `.projects/<project-id>` 根目录。右侧详情抽屉包含当前绑定、文件系统浏览器和项目管理链接。普通新 chat 会清除继承的全局项目选择；从项目页明确导航仍保留为一次性意图。

空白浏览器路由使用一个短期 DSH session id，不插入 OpenWebUI chat 记录。第一条被接受的 prompt，或第一次成功的 Workspace 或 Terminal 操作，会原子插入该记录并绑定已有 DSH session。Workspace 立即打开抽屉，并在后台执行幂等绑定请求；Terminal 则等待有效 PTY 租约。任一请求成功后，嵌入 frame 都会发送物化事件；父页面仅接受来自当前同源 frame 的事件，随后替换 URL 并刷新侧栏。

只有尚无 Agent run 的 chat 可以更换项目。一个数据库事务同时更新 OpenWebUI chat、WangH Agent session、项目上下文快照和确定性 DSH session id。第一条消息之后，选择器会锁定。浏览器 RPC 不能提交任意 cwd 或 DSH workspace id：代理会把创建和文件操作重写到服务端计算的根目录。

### 按需租约 Terminal

顶部栏分别提供 workspace 和 Terminal 图标按钮。打开 Terminal 时，xterm 在同一个右侧抽屉中挂载，随后才请求 PTY。服务端复用用户现有的 `default` 运行时 context，根据用户与 chat 推导一个确定性 PTY id，依次删除任何陈旧实例、应用 chat 范围 cwd，再创建替代实例。

浏览器只接收短期租约以及限定范围的 WebSocket 和关闭路径。关闭抽屉、socket 断开、组件卸载、替换租约或超过连接超时都会删除 PTY。创建响应无效时，也会先删除刚创建的 PTY 再返回错误。因此，项目或 chat 只改变文件系统范围，不会创建另一个长期 Terminal context。

### 与现有决策的关系

此集成不取代关于建议性 [LLM 目录](../architecture/2026-07-15-llm-model-catalog-and-acp-selection.md)、[Web session 模型选择器](2026-07-24-web-session-model-selector.md)、[pi-ai 每模型推理声明](2026-08-08-pi-ai-per-model-reasoning-declarations.md)、[workspace 输入区选择器](2026-08-07-workspace-picker-composer-entry.md)或[持久 PTY](2026-07-16-persistent-pty-sessions.md)的决策。这些机制仍是 DSH 原生约定。本记录描述范围更窄的 OpenWebUI 嵌入策略，以及把这些机制投影到 WanglabHarness 的服务端边界。

## 考虑过的替代方案

**暴露数据库或 DSH 原生目录中的所有模型。** 已否决，因为发现不等于管理员授权。这会重新引入隐藏、禁用、连接失效或租户无权访问的模型，并使 OpenWebUI 模型页失去可信度。

**根据模型名称或 OpenWebUI 元数据猜测推理等级。** 已否决，因为 Claude、GPT、Gemini、DeepSeek 和私有兼容端点具有不同的精确词汇。只有选定的 DSH 适配器能校验协议值。

**保留全局项目选择器或用模态框打开 workspace 管理。** 已否决，因为 workspace 是对话执行上下文。右侧抽屉让文件和 Terminal 能与 transcript（文本记录）并列显示，而空 chat 原子绑定可防止运行中途切换目录。

**为每个 chat 或项目创建一个持久 Terminal context。** 已否决，因为用户隔离已属于 WangH 运行时 context，文件系统隔离则属于限定范围的 cwd。每 chat context 会增加容器、恢复状态和清理工作，却不会加强路径边界。

**随每个对话启动 PTY。** 已否决，因为多数 chat 永远不使用交互式 Terminal。按需租约会移除空闲 shell，并使关闭或断开成为有界清理事件。

## 验证

后端测试固定管理员专属模型投影、首标签元数据、精确等级保留与按用户记忆、确定性 workspace 和 Terminal id、草稿物化、空 chat 原子绑定、首个 run 后锁定、Terminal 先设置 cwd 再创建的顺序，以及无效创建响应后的清理。客户端测试固定合并模型分组、悬浮简介、图片能力标识、Workspace 与 Terminal 物化通知、workspace 绑定、Terminal 连接和延迟租约清理。类型检查、GUI 测试、构建后 Web 回放、OpenWebUI Svelte 检查、生产构建和独立候选浏览器运行覆盖组合后的界面。

## 后果

从首次嵌入绘制到模型回复，选定模型身份保持稳定；选择器反映管理员在 OpenWebUI 其他位置管理的同一模型名册。推理行为遵循精确 DSH 能力，同时保留每个用户最后一次有效选择。放弃的空白页面不会留下侧栏 chat 记录，其短期 DSH session 会在配置的 TTL 后被清理。每个已物化对话都有清晰的文件系统根目录，项目选择是显式的，并在执行开始后不可变；文件和 Terminal 与 Chat、Trajectory 并列存在。共享运行时维持一个用户 context，而确定性租约 PTY 防止 Terminal 数量无限增长。短时目录缓存可能让刚保存的管理员变更最多延迟配置的数秒；正常重新打开或强制重试随后会读取变更。
