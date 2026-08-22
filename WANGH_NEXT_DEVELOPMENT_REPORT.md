# WangH 运行时与所有权说明

**状态:** `0.6.0-rc.5` 候选

**目标容量:** 500–1,000 注册用户、20+ 日常在线用户

**候选入口:** `127.0.0.1:9876`

**生产保护:** `3001` / `wanglabai:0.5.10` 不在候选操作范围

本文是当前架构的唯一权威说明。历史功能变化和测试记录放在
`VERSION_NOTES.md`，不再把 RC.1/RC.2 的临时实现混入现行流程。

## 1. 唯一主路径

```text
Browser
  -> OpenWebUI: auth, admin models, chat index, folders, attachments, billing UI
  -> WangH: ownership, model projection, run admission, cwd, relay, settlement
  -> shared DSH worker: native Chat, Trajectory, title, tools, Workspace/Terminal UI
  -> signed executor route: per-user filesystem, Shell and PTYs
  -> Terminals/OpenTerminal: lazy executor lifecycle and filesystem boundary
```

DSH Worker 与用户 executor 是两个资源：

- DSH Worker 是少量常驻、多 Session、无用户 HOME/Workspace 挂载的热服务。
- executor 是按活跃执行用户懒创建的隔离容器，不包含 DSH。
- 一个用户活跃期间只有一个 `default` executor context；对话与项目隔离由 cwd
  完成，不为每个对话创建容器。

## 2. 所有权

| 资源 | 唯一所有者 | 生命周期与职责 |
| --- | --- | --- |
| 用户、组、权限 | OpenWebUI | 登录、访问控制与管理员配置 |
| 管理员模型目录 | OpenWebUI | 用户可见模型、标签、头像、协议和连接的唯一来源 |
| Chat 索引、文件夹 | OpenWebUI | 左侧列表、置顶/归档/文件夹与 DSH Session 的持久映射 |
| Chat/Trajectory/标题 | DSH | 原生会话、事件流、工具循环和模型生成标题 |
| Run 与结算 | WangH | 准入、恢复、搜索中继、usage receipt 和幂等扣费 |
| Workspace 绑定 | WangH | 从已授权 Chat/Project 派生服务端 cwd |
| executor 容器 | Terminals | 每活跃执行用户一个，空闲回收，不删除持久数据 |
| UI Terminal PTY | OpenTerminal | 用户打开右侧 Terminal 时创建，关闭/断线时删除 |
| 模型工具 PTY | executor gateway | DSH Terminal 工具创建，受 Run capability 和 cwd 限制 |
| 文件展示 | DSH Workspace | 原生右侧抽屉；WangH 只保留认证、配额与下载边界 |

模块边界对应为：

- `utils/agent_workspace.py`: 唯一 Workspace 根、项目/对话路径、资源头。
- `utils/agent_terminal.py`: Terminal 连接选择、policy、route token 与连接缓存。
- `routers/agent_files.py`: 真实文件、上传、下载与配额 HTTP API。
- `routers/dsh_web.py`: 已授权 Chat 到 DSH/Workspace/Terminal 的同源代理。
- `routers/agents.py`: Run、项目、模型 relay、搜索与结算，不管理文件或 PTY。

## 3. 请求流程

### 3.1 登录与空白新对话

1. 登录只读取用户、权限、模型和会话索引，不启动 DSH 用户进程或 executor。
2. 新对话由浏览器创建 `draft-<32 hex>` 身份，DSH 可加载原生模型目录。
3. 空草稿不写 OpenWebUI Chat 行，不出现在左侧列表。
4. 放弃的空草稿按 TTL 有界回收。

旧的认证时 executor warmup、`POST /agents/runtime/warmup` 与重复的
`GET /agents/workspace` 已删除并 tombstone。它们不能通过环境变量重新打开。

### 3.2 首次 Prompt

1. WangH 校验用户、模型可见性、协议、单用户并发与草稿所有权。
2. 首次被接受的 Prompt 原子物化一个 Chat 和一个持久 DSH Session 绑定。
3. Session 通过 rendezvous hashing 分配到 4 个共享 DSH Worker 之一并持久保存。
4. DSH 执行原生 Agent loop；纯模型对话不创建 executor。
5. DSH 异步生成标题，WangH 更新 Chat 索引并刷新左侧列表。

### 3.3 Workspace

1. 用户点击 DSH 右上角 Workspace，打开原生右侧 details drawer。
2. 未选择项目时 cwd 是当前对话的哈希目录；不会弹出文件夹选择窗口。
3. 选择项目只提交管理员可验证的 project id，WangH 再派生项目 cwd。
4. 首次实际文件访问才解析 executor route；浏览器不能提交任意绝对路径。

```text
user root:    /home/user/workspace
conversation: /home/user/workspace/.wangh/chats/<sha256(chat_id)>
project:      /home/user/workspace/.projects/<project_id>
attachments:  <current root>/.attachments
```

### 3.4 Terminal

1. 用户点击同一右侧抽屉中的 Terminal。
2. WangH 物化草稿（若需要）、校验 Chat 所有权并解析用户 `default` executor。
3. 服务端执行 `mkdir cwd -> set cwd -> create PTY`，返回短期 scoped lease。
4. WebSocket 只接受同一用户、Chat、lease 和确定性 terminal id。
5. 关闭抽屉、组件卸载、断线或 lease 超时都会 `DELETE` PTY。

UI PTY 与模型工具 PTY 共享同一个用户容器和文件系统，但不是同一个 Shell 会话；
前者由 OpenTerminal 管理，后者由 executor gateway 管理。两者分别通过
`OPEN_TERMINAL_MAX_SESSIONS=4` 与 `AGENT_EXECUTOR_MAX_TERMINALS=4` 限制，值与
`AGENT_MAX_CONCURRENT_JOBS_PER_USER=4` 来自同一 policy。

## 4. 容量模型

候选固定基线：

```text
4 x shared DSH worker          always hot, multi-session
1 x WebUI control plane       async relay and local dispatcher
0..N x user executor          only active filesystem/Shell/Terminal users
64 global admitted runs       default candidate ceiling
4 concurrent jobs/user        fairness ceiling
30 min executor idle timeout  container removed, data retained
10 min DSH Agent idle timeout hot handle released, session retained
```

注册和登录不会增加进程。普通模型对话复用 4 个热 Worker；只有正在使用文件、Shell
或 Terminal 的用户占用 executor。因此 1,000 个账号不等于 1,000 个 DSH 或容器。

扩容顺序：

1. 先观测 provider latency、DSH loop delay、活跃 Run、队列深度、executor cold-start
   和宿主 CPU/RSS。
2. Run 饱和时增加全局准入或 DSH shard；已有 Session 继续使用持久 assignment。
3. executor 饱和时扩宿主资源池或 Terminals 节点，不复制 DSH 到每个用户。
4. WebUI 进程水平扩容前，必须把 `dsh_web.py` 的短期 Terminal lease/attached 状态
   迁移到 Redis 或配置同一 Chat 的粘性路由。当前候选使用一个 Uvicorn worker；
   这不影响 20+ 在线用户的异步模型流，但不能被误称为多进程 Terminal 已完成。

## 5. OpenWebUI 与 DSH 裁剪原则

必须保留的 OpenWebUI 能力：鉴权、用户/组、管理员模型、Chat 索引、左侧文件夹、
附件、订阅/余额、审计、兼容 `chat/completions`、`responses`、`messages` 与 Gemini
`v1beta` 接口。这些是控制面，不是遗留 UI。

已移除或 tombstone 的重复能力：Functions、Tools、Prompts、Skills、Retrieval、
Pyodide、Code Interpreter、浏览器直连 Tool/Terminal Server 管理、认证时 executor
预热、第二套 Workspace 状态 API。未知旧 API 不允许回落到 SPA `200 text/html`。

WangH 不复制 DSH 的上下文拼接、compaction、Agent loop、模型 effort、标题或工具卡片。
DSH 内部的 composition 也不直接成为产品模式；当前只公开 `minimal` 与 `standard`。

管理员连接以一个协议级 `api_type` 和一个精确上游模型 id 到显示元数据的 `models`
映射描述。协议决定 DSH 使用 Chat Completions、Responses、Anthropic Messages 或
Gemini `v1beta` 原生适配器；模型映射只解决管理员目录与上游 id，不复制 effort、
上下文或工具语义。reasoning 等级及用户按模型记忆继续由 DSH 管理。

## 6. 当前验证与发布边界

RC.5 门禁覆盖：后端 Workspace/Terminal/模型/草稿/搜索/计费定向测试、DSH provider
与 UI 合约、Python 编译、前端构建、候选 Docker 构建以及真实浏览器 E2E。浏览器
验收已经覆盖空白对话、首次 Prompt、原生标题、管理员模型目录、Workspace、Terminal
PTY 释放和真实 `web_search_call`。Chat Completions、Responses、Anthropic Messages 与
Gemini `v1beta` 还必须各有一条真实成功请求和 New API 权威计费 receipt；本地 payload
转换或本地估价不能替代这项检查。

嵌入式 DSH 的可用宽度可能小于独立三列布局的最小宽度。此时已打开的 Workspace
或 Terminal 必须成为 iframe 内的右侧覆盖抽屉并保留挂载状态，不能被布局让步算法
压成 `0px`，也不能让中心会话头部覆盖抽屉的指针命中层。独立 DSH 继续使用原三列
布局；浏览器验收必须直接检查抽屉的非零矩形、xterm 连接、关闭按钮可点击以及显式
关闭后收到 PTY lease `DELETE 204`，而不是只断言按钮或请求存在。

DSH 的 `standard` preset composition 保持上游源码原样，WangH 只做产品名、租户边界、
管理员模型和计费投影。模型通道的临时上游错误必须通过绕过 WangH 的同协议直连复现
后再归因；当前 `Grok 4.2 multi-agent` 的 `503` 已按此规则确认来自 New API 上游。

全仓 `svelte-check` 仍有未触及的 OpenWebUI 基线类型债务；发布记录必须分别列出，
不能用定向通过掩盖，也不能把基线债务误报为本次 Workspace/Terminal 回归。

候选发布只允许使用 `wangh/deploy/candidate/rollout.sh`。旧 RC 标签不可移动，生产
`3001`、生产镜像和所有数据卷不可清理；镜像清理只删除无容器引用且明确属于候选
中间构建的对象。
