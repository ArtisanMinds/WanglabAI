# Agent Note: WangH workspace 投影与延迟加载能力

Status: implemented

[English](2026-09-01-wangh-workspace-projection-and-lazy-capabilities.md) | 中文

## Problem

[会话 Workspace 与终端界面](2026-08-22-session-workspace-terminal-surfaces.md)决策拥有浏览器布局，[WangH 嵌入式对话所有权](2026-08-24-wangh-embedded-conversation-ownership.md)决策拥有 OpenWebUI/DSH 的高层边界。已经完成的集成还需要一条持久规则，用于把选定项目投影到 OpenWebUI 原生侧栏文件夹、让 Files 和持久终端跨 Agent Run 携带同一个 workspace 身份、避免 Skill 正文进入常驻模型上下文，并在不增加重复行的前提下展示权威费用。

缺少这条规则时，绑定项目的对话可能仍散落在侧栏中，后续 Agent Run 可能继承绑定首个 Run 的终端凭据，每个已安装 Skill 或时钟值都可能扰动请求前缀，浏览器也可能脱离其限定的指标独立展示费用。

## Decision

未选择项目的 draft 获得私有 `.wangh/chats/<user-chat-hash>` 执行根目录，并保持在项目文件夹之外。选定项目解析到 `.projects/<projectId>`。第一条被接受的提示词实体化 draft 时，Host 解析或创建一个使用该项目 id 标记、归当前用户所有的 OpenWebUI 文件夹，并把对话分配给它；匹配使用该标记，而不是可变的文件夹名称。项目绑定优先于手动侧栏文件夹，而移除不存在的项目自动绑定不会清除无关的手动文件夹。Host 返回权威文件夹 id，使 OpenWebUI 刷新并展开匹配的侧栏文件夹，同时同步 `selectedFolder`。

Host 派生的 workspace 绑定是唯一 cwd 权威。浏览器上传、拖拽、目录创建、导航、预览、模型可见的文件与 Shell 工具，以及底部 Terminal 都解析该绑定。终端凭据仅为交互式 PTY 路径携带 `persistent_terminal`；当用户、DSH 会话和 cwd 均未改变时，它可以跨越新的 Agent Run。普通进程仍绑定单个 Run，会话或 cwd 变化时不能复用该 PTY 凭据。

常驻模型上下文只包含路由所需的已启用、模型可调用 Skill 目录项，即每项的名称与简介。完整说明仅在模型调用 `skill(name)` 或用户显式调用对应斜杠入口时读取。WangH 不挂载或强制提供全局 `time-context`；`clientTimeZone` 仍是持久用户消息元数据，只有有意注册 DSH 原生能力的组合才会把时间指引交给模型。

助手消息仅在悬浮或键盘聚焦时，在时间、耗时、TTFT 和吞吐指标旁显示当前轮次的权威 `Cost`。对话的权威累计金额与底部的轮次、步骤、LLM/工具耗时、缓存和 token 信息共用一行。两个值都来自 New API/DSH 计费回执；浏览器既不估算价格，也不改写模型身份或用量。

## Alternatives considered

**使用项目名称作为侧栏文件夹键。** 名称可变，并可能与用户创建的文件夹冲突。私有项目 id 标记为集成提供稳定身份，同时不会采用无关文件夹。

**让每个界面提交自己的 cwd。** 浏览器状态可能陈旧或被伪造，独立解析会让 Files、工具和 Terminal 漂移到不同目录。一个服务端派生绑定使所有执行界面保持一致。

**为每个 Agent Run 创建新 PTY。** Run 拥有提供方凭据和计费归属，但交互式 Shell 属于持久会话 workspace。重新创建会丢弃 Shell 状态并增加进程数量，却不会改善隔离。

**在每个请求中注入全部 Skill 正文和当前时间。** 提前注入正文会在 Skill 无关时仍消耗上下文并破坏前缀缓存稳定性；持续变化的时钟会使原本可复用的前缀失效。摘要发现加显式加载保留 DSH 的渐进披露约定。

**在永久的第二行渲染轮次与对话费用。** 这会重复指标层级并占用 transcript 空间。上下文式轮次详情加一个累计页脚，使两个金额都可发现且不与消息内容竞争。

## Consequences

在第一条提示词前选择项目，现在会同时确定执行根目录和对话的 OpenWebUI 原生文件夹。右侧 Files 面板、模型工具和底部 Terminal 观察同一根目录，而未选择项目的对话保留隔离的私有目录，不会伪装成已选择项目。

持久 PTY 在常规 Run 轮换间保持热状态，而不会扩大进程凭据。Skill 路由对模型保持可见，但说明正文和可选时间上下文只在调用时进入历史，从而提高提示词稳定性和缓存复用。

文件夹创建与首条提示词实体化增加一个 Host 拥有的同步步骤。计费可能在生成后结算，因此界面保留上次确认的回执，并在更新的权威值到达时刷新现有指标界面。

## Testing

项目文件夹测试固定基于标记的创建与复用、首条提示词分配、手动文件夹保留、`selectedFolder` 同步和 draft 项目恢复。Workspace 与 Terminal 测试固定针对绑定根目录的上传和预览、持久 PTY 跨 Agent Run 复用，以及跨会话或 cwd 变化时的拒绝。Skill 测试固定仅摘要目录上下文、调用时正文加载和不存在强制时间上下文；对话 UI 测试固定仅悬浮显示的轮次 `Cost`，以及共享页脚行中的累计费用。
