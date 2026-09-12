# Agent Note: Preset 工具默认可用

Status: implemented

[English](2026-09-08-preset-default-tools.md) | 中文

## Problem

[Workspace 决策](2026-09-05-workspace-files-and-capability-defaults.md)中的可选能力默认关闭策略要求用户在任务开始前启用普通工具。已安装的 PDF 指引可能被 Skill loader 隐藏，Work 的完整 preset 也会表现为受限的 Chat 会话。自动写入的空选择没有用户来源标记，单独查看时无法与用户显式选择区分。

## Decision

[Work 编排与 Market 草稿决策](2026-09-09-work-orchestration-and-market-drafts.md)取代下文的编排手动默认值和 Market 插入当前草稿行为。其余 Skill、权限和显式选择规则继续有效。

Chat 选择 `minimal`：保留文件、Shell、Fetch、基础文档处理和压缩，Search 需要显式开启，Skill、Ask Question 和专用工具不可用。Work 选择 `standard`，默认启用包含 Search、任务、目标和后台作业控制在内的原生工具；Ask Question、子代理和工作流默认关闭，需要手动选择。模型自行决定何时调用已启用工具，无需先加载文档 Skill。执行权限、用户隔离、审批和配额仍由各自已有机制管理。

拓展包含手动询问、编排开关和显式 Skill 命令。Skill 分组默认折叠，不展示空 MCP 分组。演示文稿、论文、专利、公众号写作和报告等复杂流程设置 `disable-model-invocation: true`；选择时将原生 `/name` 调用插入草稿，发送时由 `dsh-tool-skill` 加载完整指令，并沿用已有 `skill-invocation` 上下文记录。对话中的该行按语言显示 `Skill loaded` 或 `已加载技能`。选择操作保留文本和附件，不发送消息；基础文档工具没有 Skill 条目。

工具开关沿用已有持久事件，并带有 `source: 'user'`；自动恢复与 preset 操作不添加该标记。批量动作只影响可选工具。被旧选择限制的 Skill 在调用前先经原生 Skill 选择 RPC 启用，再插入草稿。冷恢复只忽略首轮之前紧邻自动工具初始化的旧初始空 Skill 选择。较晚的显式空集合或非空集合仍然有效。此决策仅取代 Workspace 记录的默认能力部分；其布局、数据归属和回收理由仍有效。

宿主注册表分别挂载工作区和内置文件系统 Skill 提供方。冷草稿还没有可供 Executor 使用的活动 AgentRun 路由；若所有根共用一个提供方，工作区扫描会在读取已安装的 Skill 之前失败。基础组合包将 `DSH_BUNDLED_SKILL_DIR` 显式传给隔离的宿主提供方；浏览器读取目录不会启动 Agent。Executor 可用后，已有注册表排序仍保留项目和用户 Skill 的覆盖优先级。

Files 在文件树和预览工具栏提供原始文件下载，预览超过大小限制后也可下载。WangH 解析当前用户所拥有的聊天，校验当前工作目录路径，再从该用户的 Executor 流式读取。下载不使用预览缓冲区。`DSH-better-sidebar` 参考仓库展示了这一交互，但其当前远程与会话 API，以及宿主本地文件和 PTY 路由，与 vendored runtime 和私有执行模型不匹配。本次集成采用已有授权 Files 路由，不挂载整个插件包。

OpenWebUI market 将每个用户勾选的技能库写入已有设置记录，与会话内 Skill 启用状态分别管理。技能库初始为空；市场展示各流程的用途、输入、输出和任务示例，原生浏览器目录只列出已勾选项。经过校验的桥接使用已有 Skill 选择 RPC 和输入状态机插入命令与示例，并保留草稿。能力页以勾选状态对照模式默认值和实际工具选择，Fetch 在 Search 之前且图标不同。PPT_Gen 采用公开命令 `/ppt-gen`，复用上游设计参考，在本地将可编辑 PPTD 转为 PowerPoint；既有 Draw.io 路径也保持可用。完整指令仍仅在用户调用后加载。

## Alternatives considered

- **要求先选择文档 Skill：** 未采用，因为普通 PDF 和 Office 操作直接使用已安装的执行工具，只有复杂流程需要确定性加载指令。
- **默认启用编排：** 未采用，因为子代理和工作流需要用户明确选择，与基础工具可用性分别管理。
- **丢弃所有旧选择：** 未采用，因为用户后续选择必须在恢复后保留。只有已识别的自动初始化事件对具备明确迁移规则。
- **挂载完整侧栏插件：** 暂缓，因为需要新版宿主 API 和私有用户执行适配。已有 Files 面板可提供下载，无需改变会话持久化或增加 Terminal 管理者。

## Consequences

Work 比 Chat 提供更多基础工具定义；子代理和工作流需要明确开启，Chat 的搜索也需要显式选择。复杂 Skill 仅在 Work 中提供，并在调用时加载；两种模式的基础文档操作均无需调用指令加载器。用户已有的显式选择在当前 preset 能力范围内继续有效。网关执行拒绝与恢复回归、组装后的 Skill 调用记录和原始文件下载检查覆盖这些可观察行为；工具可用不等于上游已支持对应的原生搜索协议。
