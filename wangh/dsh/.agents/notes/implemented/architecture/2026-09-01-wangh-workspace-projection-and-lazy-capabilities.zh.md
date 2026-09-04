# Agent Note: WangH workspace 投影与延迟加载能力

Status: implemented

[English](2026-09-01-wangh-workspace-projection-and-lazy-capabilities.md) | 中文

## Problem

[会话 Workspace 与终端界面](2026-08-22-session-workspace-terminal-surfaces.md)决策拥有浏览器布局，[WangH 嵌入式对话所有权](2026-08-24-wangh-embedded-conversation-ownership.md)决策拥有 OpenWebUI/DSH 的高层边界。集成使用一条持久规则，把选定 Workspace 与子空间投影到 OpenWebUI 原生侧栏文件夹、让 Files 和持久 Terminal 跨 Agent Run 携带同一个 Workspace 身份、避免 Skill 正文进入常驻模型上下文，并在不增加重复行的前提下展示权威费用。

缺少这条规则时，绑定 Workspace 的对话可能仍散落在侧栏中，后续 Agent Run 可能继承绑定首个 Run 的 Terminal 凭据，每个已安装 Skill 或时钟值都可能扰动请求前缀，浏览器也可能脱离其限定的指标独立展示费用。

## Decision

未选择 Workspace 的 draft 获得私有 `.wangh/chats/<user-chat-hash>` 执行根目录，并保持在 Workspace 文件夹之外。选定 Workspace 根目录解析到 `.projects/<projectId>`，并拥有一个使用该 id 标记的 OpenWebUI 根文件夹。该根目录下的原生子文件夹可作为子空间选择：cwd 保持根目录不变，选中的子文件夹成为未来对话的 `folder_id`。选择后仍停留在 `/` 的 New Chat Hero，只有第一条被接受的提示词才创建 OpenWebUI 对话并将其分配到选中目录。匹配使用私有项目 id 标记，而不是可变名称；实体化后 Host 返回权威文件夹 id，使 OpenWebUI 刷新并展开对应侧栏文件夹。

Host 派生的 workspace 绑定是唯一 cwd 权威。浏览器上传、拖拽、目录创建、导航、预览、模型可见的文件与 Shell 工具，以及底部 Terminal 都解析该绑定。Composer 将 PNG、JPEG、WebP 与 GIF 保留为原生多模态附件；其他文件均上传到绑定根目录，并在草稿中插入结构化文件引用。Composer 与 Files 面板共用同一个上传操作，操作完成前不可发送；操作完成后 Composer 会提示复制后的工作区路径，绝不会把桌面源路径交给 Agent。终端凭据仅为交互式 PTY 路径携带 `persistent_terminal`；当用户、DSH 会话和 cwd 均未改变时，它可以跨越新的 Agent Run。普通进程仍绑定单个 Run，会话或 cwd 变化时不能复用该 PTY 凭据。

原生“拓展”菜单会在 Session 可用时预取 `tool.list` 与 `skill.list` 清单。首次打开直接读取驻留目录；相邻模式控件已经标识 Chat、Work 或自定义模式，因此菜单入口只显示“拓展”。Shell、文件发现与读取、图片读取和 Skill loader 是隐藏核心能力。Chat 展示 Search、Fetch、代码组和已安装文档 Skill；Work 还展示已安装的后台任务、子代理、工作流、用户询问和其他 Tool 条目。所有可见 Tool 与 Skill 初始均为关闭，选择通过 `tool.select` 或 `skill.select` 记录并强制执行；单项提交后菜单保持打开，用户可以一次修改多项能力。常驻模型上下文只包含已启用且模型可调用的 Skill 名称与简介；完整说明仅在模型调用 `skill(name)` 或用户显式调用对应斜杠入口时读取。Search 使用模型中立的 `wanglab-mcp` provider，Fetch 使用 DSH 的 HTTP provider；所选模型通过自己的协议 adapter 接收这两个函数工具。Chat 与 Work 在各自 preset 组合内注册原生 `time-context`，但不额外暴露拓展开关。其浏览器时区时间快照可跨 Agent step 复用五分钟，内部上下文节点会被消费，但不会渲染到对话中。

助手消息仅在悬浮或键盘聚焦时，在时间、耗时、TTFT 和吞吐指标旁显示当前轮次的权威 `Cost`。对话的权威累计金额与底部的轮次、步骤、LLM/工具耗时、缓存和 token 信息共用一行。两个值都来自 New API/DSH 计费回执；浏览器既不估算价格，也不改写模型身份或用量。

## Alternatives considered

**使用 Workspace 名称作为侧栏文件夹键。** 名称可变，并可能与用户创建的文件夹冲突。私有项目 id 标记为集成提供稳定身份，同时不会采用无关文件夹。

**让每个界面提交自己的 cwd。** 浏览器状态可能陈旧或被伪造，独立解析会让 Files、工具和 Terminal 漂移到不同目录。一个服务端派生绑定使所有执行界面保持一致。

**为每个 Agent Run 创建新 PTY。** Run 拥有提供方凭据和计费归属，但交互式 Shell 属于持久会话 workspace。重新创建会丢弃 Shell 状态并增加进程数量，却不会改善隔离。

**在每个请求中注入全部 Skill 正文和当前时间。** 提前注入正文会在 Skill 无关时仍消耗上下文并破坏前缀缓存稳定性；持续变化的时钟会使原本可复用的前缀失效。摘要发现加显式加载保留 DSH 的渐进披露约定。

**在永久的第二行渲染轮次与对话费用。** 这会重复指标层级并占用 transcript 空间。上下文式轮次详情加一个累计页脚，使两个金额都可发现且不与消息内容竞争。

## Consequences

在第一条提示词前选择 Workspace，会在不离开 Hero、也不创建对话记录的情况下同时确定执行根目录和 OpenWebUI 原生文件夹。子空间只改变其 Workspace 根目录内的侧栏位置。右侧 Files 面板、模型工具和底部 Terminal 观察同一根目录，未选择 Workspace 的对话保留隔离的私有目录。

持久 PTY 在常规 Run 轮换间保持热状态，而不会扩大进程凭据。Skill 路由对模型保持可见，但说明正文只在调用时进入历史。时间作为缓存的模型输入存在，而不是由用户管理的拓展或可见对话项。

文件夹创建与首条提示词实体化增加一个 Host 拥有的同步步骤。计费可能在生成后结算，因此界面保留上次确认的回执，并在更新的权威值到达时刷新现有指标界面。

## Testing

Workspace 文件夹测试固定基于标记的根目录复用、嵌套子空间选择、Hero 常驻、首条提示词分配和 `selectedFolder` 同步。Workspace 与 Terminal 测试固定 Composer 与 Files 面板针对绑定根目录的上传、返回目标位置的反馈、多模态图片与普通文件分流、结构化引用、预览、持久 PTY 跨 Agent Run 复用，以及跨 Session 或 cwd 变化时的拒绝。能力测试固定原生目录预取、过滤与选择、单一“拓展”入口、仅摘要 Skill 上下文、调用时正文加载和五分钟时间快照复用；对话 UI 测试固定不显示 `time-context` 节点、仅悬浮显示的轮次 `Cost`，以及共享页脚行中的累计费用。
