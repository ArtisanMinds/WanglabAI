# Agent Note: WangH 嵌入式对话所有权

Status: implemented

[English](2026-08-24-wangh-embedded-conversation-ownership.md) | 中文

## Problem

WangH 在 OpenWebUI 对话中嵌入 DSH Web 客户端。OpenWebUI 拥有身份验证、管理员管理的模型权限、侧边栏记录、Workspace、标题和计费，DSH 拥有 agent 事件日志、能力组合、模型选择、文件和 Shell 执行。让两个应用同时创建对话、选择 Workspace、生成标题或维护 transcript，会导致重复记录、工作目录不一致、运行时反复启动，以及常规模型或 Workspace 变更时的界面重载。

部署必须支持数百名注册用户和超过二十的常规并发，不能为每个对话常驻一个 DSH 进程或终端。用户的模型、workspace、模式、Skill 和计费选择仍需要确定的会话语义与租户隔离。

## Decision

WangH 使用共享热 DSH worker 池。Agent 会话继续按租户隔离，并按稳定亲和键路由到 worker；浏览器对话不拥有常驻 DSH 进程。终端是独立、按需创建的执行资源，并具有单用户并发上限。

新对话以浏览器生成的 draft 路由 id 开始，不创建 OpenWebUI 对话行。选择 Workspace 后仍停留在 New Chat Hero 与 `/` URL；第一条被接受的提示词会实体化且只实体化一条 OpenWebUI 记录，并绑定已有 DSH Session。打开或更换模型、Workspace 选择器、文件抽屉或 Terminal 都不会创建侧边栏对话。OpenWebUI 不保存重复消息 transcript；DSH 的仅追加 Session 日志仍是对话真源。

在第一条提示词之前，编辑器显示 Workspace 选择。未选择的 draft 使用其私有对话目录；选择共享 Workspace 根目录后，采用一个不可变 cwd 为该根目录的空白 DSH Session。OpenWebUI 原生子文件夹可作为子空间选择：同一 Workspace 根目录内只改变侧栏位置，不改变 cwd，也不创建新的 DSH Session。切换根目录会把常驻浏览器文档重定向到同一热 Worker 上的新 Session。第一条提示词会锁定该绑定。文件 RPC、模型可见的文件系统与 Shell 工具、Skills 和底部 Terminal 都解析到同一 cwd。共享 Workspace 按用户和根目录复用一个 PTY；私有 Workspace 按用户和对话使用一个 PTY。存活 PTY 会被复用，显式关闭会释放它，Workspace 变更绝不会复用另一 cwd 的 PTY。

公开模式目录只包含 Chat 和 Work。两者都把 Shell、文件发现与读取、图片读取、Skill loader 和上下文压缩作为不重复显示的核心能力。原生“拓展”菜单读取每个 Session 的实际 `tool.list` 与 `skill.list` 目录：Chat 展示 Search、Fetch 与代码组，Work 还展示后台任务、子代理、工作流、用户询问和已安装文档 Skill。所有可见拓展初始均为关闭。选择通过 `tool.select` 或 `skill.select` 记录，并由能力所属 registry 强制执行；未安装能力不会以合成选项出现。完整 Skill 正文只在被选择并调用时进入模型上下文。

OpenWebUI 的管理员管理模型目录是投影到嵌入客户端的唯一模型名单。管理员标签定义可见分组，模型元数据提供显示名、简介、模态和图标。每个精确的用户与模型组合会恢复用户上次接受的推理档位；如果没有，则使用 DSH 适配器拥有的 `defaultEffort`。初始嵌入身份和带修订号的浏览器缓存，会在权威 RPC 刷新时继续显示当前模型和上次成功的目录。

OpenWebUI 是嵌入式顶层对话的唯一标题权威。其原生任务模型、提示模板与 provider adapter 生成标题，compare-and-set 写入只替换占位标题；不存在复制提示词或 DSH 刷新兜底。WangH 只在 Worker 镜像中禁用 DSH 首轮标题插件，拒绝嵌入端 `session.refreshTitle`，并把 OpenWebUI 标题投影到常驻 DSH 文档。对话页脚读取权威计费回执：当前轮次金额不包含标题生成，累计对话金额包含每笔已结算费用。待结算回执使用有界指数轮询。

模型可见身份和动态策略上下文使用 WangH 产品名。持久上下文来源为回放保留精确生产方 id，浏览器界面则把系统提示词生产方投影为 `WangH`。

## Alternatives considered

**为每个用户或对话运行一个 DSH 进程。** 这会让进程和监视器的常驻量随活跃用户而不是工作增长，使常规并发耗尽内存和启动容量。共享 worker 在不复制运行时的前提下隔离会话。

**让 OpenWebUI 和 DSH 同时持久化消息历史。** 两份 transcript 需要持续对账，并使标题、工具和重试所有权变得含糊。OpenWebUI 保留路由元数据和侧边栏行；DSH 保留对话日志。

**无论 workspace 如何都为每个对话保留一个终端。** 项目对话会反复创建等价 Shell，而在不相关目录间复用私有 Shell 会违反隔离。由 workspace 派生的 scope 只在 cwd 身份共享时复用。

**维护第二份 WangH 能力目录。** 静态浏览器列表可能暴露当前 DSH 组合中不存在的 Tool 或 Skill，并会随插件变化而漂移。原生 Session 目录是唯一可选清单，其 registry 强制执行每次选择。

**随机选择模型初始推理档位。** 随机默认值会让相同会话的行为不同，并忽略适配器的能力知识。先使用上次接受的精确模型偏好，再使用 `defaultEffort`，这一规则可重复且感知模型。

## Consequences

空白页面不创建对话行，Workspace 和模型变更保持在同一常驻浏览器文档中，热模型元数据在首次目录加载后避免回退图标和空选择器闪烁。运行时常驻量跟随有界 Worker 池和按需 Terminal，而不是用户或对话数量。

Workspace 和 preset 选择有意在工作开始前最强。第一条提示词后更改任意一项都需要新对话，从而保持 cwd、提示词历史和缓存语义一致。拓展开关只在 Agent 空闲时操作当前 Session 的已安装目录。PDF、演示文稿和其他专项能力需要安装对应 Skill；它们不会仅因为应用可以提供而成为每轮永久提示词内容。

共享 worker 是可用性和容量依赖，因此部署健康检查和 worker 亲和性必须持续有效。权威标题和计费结果可能在助手回复后结算；界面保留上次确认值并异步刷新，而不是臆造值。
