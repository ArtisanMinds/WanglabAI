# WanglabAI RC19 开发交接

## 1. 基线

- 分支 `dev`，RC19 基线 `97614decf`；P0 rebind 修复 `3636de11d`，快速切换测试 `c8bdce791`；版本 `0.6.0-rc.19`。
- 唯一开发栈为 `wanglabai-rc13`（`9900`）；后续 RC 复用其数据库和卷。生产为 `wanglabai:0.5.10`（`3001`）。
- 当前 P0：已有对话可选中且标题栏正常，但正文不展示。工作树另有他人修改，禁止覆盖、回滚或混入无关重构。

## 2. 绝对边界

根目录 `AGENTS.md` 是最高约束。生产文件、`3001` 服务、备份与取证材料绝对只读；禁止迁移、恢复、重启、换卷、挂载或清理，恢复工作已停止。New API 只允许普通推理和读取权威模型、usage、cost、余额错误；禁止访问存储、修改配置、本地估价或改写返回。

明确不可触碰：`/home/SATA/WanglabAI/postgres-data`、`/home/SATA/WanglabAI/openwebui-data`，生产容器 `open-webui`、`open-webui-postgres`、`open-webui-redis`，以及 `new_api`、`new_api_postgres`、`new_api_redis`。获准的 dump、WAL、journal、CoW 与 forensic pgdata 只能保留，不能作为测试数据源或可写卷。

所有 RC 只用 RC13 数据库，不另建数据库、备份或卷。禁止 `docker system prune`、`compose down -v`、`rm -rf`、`git reset --hard`、`git checkout --`，不得删除用户状态。服务命令前确认项目、端口、卷和数据库 URL 均属于 RC13。

## 3. 架构与生命周期

- OpenWebUI：认证、管理员模型、聊天/附件、侧栏和唯一标题任务。
- DSH：会话、历史、reasoning、模型适配、工具循环和 UI。
- WangH：同源代理、租户、Workspace/cwd、Run 准入、搜索与计费投影。
- Terminals/OpenTerminal：按需 executor、文件、Shell、PTY，不嵌套 DSH。

4 个 DSH Worker 共享常驻；全局 64 Run、单用户 4 Run。executor 首次使用时创建并复用，服务端按 Workspace/Chat 隔离 cwd。

访问 `/` 只建草稿；选择配置后仍留在 Hero 和 `/`；首条 Prompt 成功后才物化 Chat。标题只走 OpenWebUI 异步任务，不复制首句、显示临时数字或用 DSH 兜底。

模型/Workspace 切换只改 resident 路由，不重建 iframe、Harness 或 Worker。reasoning 用用户对该模型的上次选择，否则用 DSH `defaultEffort`。协议交给 DSH adapter，WangH 不转换消息、thinking、cache、search 或 usage。

## 4. P0 根因与修复

证据：OpenWebUI Chat/Workspace 请求均为 `200`；故障对话没有 `session.history`，相邻会话却有。尚无数据丢失证据，故障在 resident rebind。

`openBlank()` 先将草稿设为 `open`；物化后的 `rebindEmbeddedTarget(..., false)` 只换注入字段，未提升 Session 或失效空历史窗口，随后 `open()` 短路。`chat-rebind` 也未关闭旧 event stream 并订阅目标 Worker，跨 Worker 时可能监听旧流。

必须原子 rebind：取消旧请求，切换 base path 与事件流，将 `blank=false` 写入 summary 和实例；若曾 `openBlank()`，失效空窗口并仅拉一次 history；历史和订阅成功后才 ACK。禁止用重载、重复 `session.list` 或 fallback 掩盖。

## 5. 产品语义

Chat：「快速开发 · Quick Development」，用于 Shell、文件、代码、网络搜索。Work：「企业协作 · Enterprise Suite」，增加规划、任务、后台作业、团队协作及完整能力。模式只决定能力清单，不重建 Harness。

入口名为「扩展 / Extensions」，复用现有图标和 i18n。文件读取、Shell、时间上下文不作开关；搜索、Fetch、代码、PDF、Word、PPT、子代理按模式展示且初始关闭。开关仅授权按需加载，不把 Skill 注入每轮 Prompt。

Workspace picker 支持默认、已有/新建目录及子目录；选择只更新草稿。物化后建立对话目录。上传/拖拽写入同一 cwd，再刷新文件树并插入引用。右侧预览文件；Terminal 从底部 Dock 打开，重开 reconnect，最多 4 PTY。

每轮消息悬浮显示 `Cost ¥...`；底部同一行显示 turns、steps、Conversation cost、LLM、Tool call、TTFT、tok/s、Cache hit、Input、Output。切换模型后仍按上游逐轮累计。

## 6. 迁移原则与顺序

负责人明确授权 WanglabAI 直接使用下列仓库的完整源码，包括复制、修改、本地化、拆分模块、合并实现和商业集成，不限于阅读或参考：

| 仓库完整名称 | 直接复用范围 |
|---|---|
| `deepseek-ai/deepseek-harness`（DSH） | Session、history/rebind/event stream、adapter、reasoning、工具、Skill、Trajectory 与 UI |
| `open-webui/terminals`（Terminals） | executor 编排、策略、生命周期和资源管理 |
| `open-webui/open-terminal`（Open Terminal） | cwd/file API、上传、Shell、PTY、WebSocket 与 reconnect |
| `anomalyco/opencode`（OpenCode） | 模型能力匹配、provider/tool 适配、Skill、Workspace、请求取消和缓存 |
| `Stack-Cairn/LiveAgent`（LiveAgent） | Tauri/Web UI、Agent 工作区、会话、模型设置、Skills/MCP 与桌面交互 |

OpenTerminal 已通过 overlay 更新到 `0.12.3` / `c0273cc3`。LiveAgent 上游已拉取到统一缓存：主线 `96e0cc60`，最新稳定版 `v1.3.0`；实际迁入代码必须锁定 commit。迁移保留原模块边界、测试和来源记录，不再写第二套 store、router 或协议转换。

应删除已被原生模块替代的旧模型目录、前端标题猜测、WangH 协议转换、本地价格估算、每用户 DSH、executor 内嵌 DSH、重复 Workspace store 和能力注册；删除前证明没有调用者。不得修改 New API 权威协议。

顺序固定为：P0 历史与事件流 -> 草稿/Workspace/上传/Terminal 统一 cwd -> 模型/reasoning/search -> 扩展/费用 -> 性能清理。每步保持可运行并有定向测试，禁止一次性大迁移。

## 7. 实现、验收与交接指令

每类状态只有一个 owner。模型/图标按管理员模型 ID 缓存；列表、历史、设置 single-flight 并取消过期请求；Skill 仅预取摘要。删除重复 RPC、wrapper、过度封装和猜测 fallback。重点入口：`Chat.svelte`、`DshSurface.svelte`、`dshSurface.ts`、`dsh_web.py`、`runtime/src/client/index.ts`、`sessions/service.ts`、`ui-conversation/src/client/apply.ts`。

前端首屏应先使用内存中的管理员模型快照、上次模型 effort、模式与 Workspace 草稿，再后台刷新；切换模型不得重新请求无关目录或重建 DSH。所有跨层调用必须能在浏览器 Network 或结构化日志中对应到唯一请求，便于定位重复加载、超时和错误 Worker。性能优化先减少 RPC、序列化、重复渲染和资源加载，不引入 C++ 或新的中间服务。

P0 验收：草稿首发后切 B 再回 A，仅一次 history 且恢复正文；跨 Worker 换流；快速 A-B-A 只提交最后请求；刷新显示历史；失败显示错误。再运行前端测试/build、相关 pytest、DSH runtime/UI 测试和 `git diff --check`，记录 rebind/ready、WebSocket 和切换延迟。只替换 RC13 服务并复用原卷。
