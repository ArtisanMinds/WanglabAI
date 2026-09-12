# Agent Note: Work 编排与 Market 草稿

Status: implemented

[English](2026-09-09-work-orchestration-and-market-drafts.md) | 中文

## Problem

手动编排开关让 Work 难以与 Chat 区分。Market 示例依赖当前对话模式，也可能写入已有草稿。Commands 与上下文用量和拓展已有的操作重复。

## Decision

Work 将 Ask Question、子代理、消息、工作流和后台任务作为必需原生工具提供。模型判断这些能力是否有助于完成任务，角色提示不要求必须委派。即使已保存的选择遗漏了必需工具，它们也保持可用；可选工具的选择在恢复时保留，但受当前 preset 能力范围约束。Chat 保留普通文件、Shell、Fetch 和文档工具，Search 手动开启，不提供复杂 Skill。此规则取代 [preset 决策](2026-09-08-preset-default-tools.md)中的模式默认值与内建工具选择优先级，其权限和 Skill 加载规则继续有效。

选择 Market 条目会展示 Skill 的用途、输入、产物和示例。点击示例后，在所选文件夹中新建未发送的 Work 草稿，并在常驻对话切换到该草稿后插入命令和可编辑文本。原对话、草稿和附件继续保存。导航或准备失败不能把内容写入另一会话。Skill 完整指令仅在发送后加载。没有待处理的本地选择时，preset chip 跟随宿主已确认的 Work 选择；同步标签不再发起一次 preset 修改。

拓展在 Work 中依次列出 Goal 和 Market，在 Chat 中依次列出手动搜索开关和 Market。Chat 仅在打开菜单时读取工具选择。启动持续 Goal 需要用户明确要求。Market 的只读模式对照将基础 PDF 和 Word 阅读编辑、表格处理、Workspace 文件及 Terminal 列为内建能力；Fetch 排在 Search 之前并使用不同图标，手动启动的持续 Goal 排在最后。

嵌入界面不提供 Commands 启动器或建议分组。拓展中的 Goal 插入原生命令。上下文用量框提供需要明确确认的 Compact，生成期间禁用。准确输入的命令继续由已有命令服务执行，目录按需加载。输入区可原位展开，保留草稿和附件。默认 256,000-token 窗口在 200,000 时预警、220,000 时进入临界色；更小窗口按比例降低显示阈值。实际模型压缩阈值由宿主管理。

输入框控件沿用 WanglabAI 0.5.10 的角标、展开后的换行提示和 300ms 缓动。CSS 按视口约束展开高度，不重建 textarea，也不测量普通按键输入。OpenWebUI 偏好桥合并发布主题、字号和 Ctrl+Enter 设置，对话插件通过已有 Hook 绑定提供发送偏好。Ctrl+Enter 被设为主发送快捷键时采用普通发送模式，Shift+Enter 和手机 Enter 换行，输入法确认不发送。

## Alternatives considered

- **编排继续手动开启：** 未采用，因为 Work 将可用能力交给模型按需选择；可用并不强制执行或绕过权限检查。
- **把 Market 示例写入当前对话：** 未采用，因为新任务需要明确采用所选目录和 Work 模式，同时保留旧文字与附件。
- **移除命令执行：** 未采用，因为 Goal、Compact 和显式调用沿用已有持久命令生命周期，仅移除重复的发现界面。

## Consequences

Work 比 Chat 提供更多工具定义，由模型决定调用哪些。执行权限仍按会话管理，准备示例不发起模型请求。聚焦 preset 和输入框检查覆盖必需工具恢复、Chat 搜索选择、确认及外部已提交的模式变化；候选浏览器验证覆盖宿主草稿交接和 Market 响应式布局。上游搜索可用性仍由提供方决定。
