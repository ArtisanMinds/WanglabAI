# WanglabAI / WangH / DSH 开发交接报告

**报告日期:** 2026-08-22<br>
**候选地址:** `http://127.0.0.1:9876`<br>
**生产地址:** `http://127.0.0.1:3001`（禁止触碰）<br>
**候选镜像:** `wanglabai:0.6.0-rc.2-05c02ff6fe-20260822075853`<br>
**候选镜像 ID:** `sha256:f39bb744cd2dbce47d5c28250e96710d6307ee8ab083f22e554966819dbb2f70`<br>
**候选源码:** `05c02ff6fec495859fefc31c7cbad94c2ca97920`<br>
**候选状态:** WebUI、4 个共享 DSH Worker、PostgreSQL 与 Redis 全部 healthy，重启数均为 `0`<br>
**浏览器验收:** Cypress `13.15.0` + Electron `118` 候选 E2E `4/4` 通过<br>
**执行器策略:** 文件、Shell 或 Terminal 首次使用时按用户懒创建 `WANGLAB_ROLE=executor`；其中不运行 DSH，空闲 30 分钟回收且不删除用户数据<br>
**本次候选滚动:** 4 个 DSH Worker、WebUI 与 Terminal policy 已同步到同一不可变 RC.2 镜像；生产 `open-webui`、`wanglabai:0.5.10` 与端口 `3001` 未变化<br>
**实际运行态:** 验收结束后候选执行器为 `0`；账号、登录、空对话和普通模型聊天不会创建用户容器<br>
**容量基线:** 面向 500–1,000 个注册账号、20+ 日常在线用户；4 个常驻多会话 DSH Worker、全局 64 路 Run 准入、单用户 1 路执行<br>
**版本保护:** `v0.6.0-rc.1` 仍指向原提交，没有 amend、覆盖或移动；RC.2 使用后续独立提交和标签<br>
**Git 交付态:** RC.2 功能、运行时、vendor overlay 与发布元数据均为独立提交；本报告作为最终验证记录单独提交

## 0. 当前结论

### 0.1 最终验收（2026-08-22）

- 模型选择器只投影 OpenWebUI 管理员启用且当前用户有权访问的模型；实测按 `China / Claude / Openai / Grok / Google` 管理员标签分组。
- 模型行和回复使用 OpenWebUI 模型头像；模型简介位于空对话标语下，选择菜单保留悬浮简介与输入模态 icon，不再显示冲突的默认 `W` 标识。
- `Claude opus 4.8` 实测提供 `Off / Minimal / Low / Medium / High / Xhigh / Max`；不提供 `Default`，首次从有效档位规则化随机选择，后续按用户和模型恢复上次选择，已验证 `High` 跨新对话持久化。
- DSH `session.create`、`session.models` 和 `session.selectModel` 使用模型声明的 OpenAI Chat、Responses、Anthropic Messages 或 Gemini `v1beta` 协议，不由 WangH 重拼 provider payload。
- DSH 产品层 `agentPreset.list` 只投影 `minimal / standard`；`standard` 在界面显示为“创造模式”，不存在第三套 Creator runtime，也不开放用户自定义 preset。
- 兼容 API 仍可携带请求级 `reasoning_effort`；浏览器 DSH 对话的强度选择只走 DSH `session.models` / `session.selectModel`。
- 候选地址为 `http://127.0.0.1:9876`；生产 `3001`、生产容器和生产数据卷未触碰。
- DSH 运行在 4 个常驻共享 Worker 中；账号、登录与普通聊天不会启动“每用户一个 DSH”。新 Session 通过 rendezvous hashing 选择 Worker，分配随后持久化，恢复时不会静默漂移到另一份空历史。
- 用户首次调用文件、Shell 或 Terminal 才创建轻量 executor。实测 executor 只有 OpenTerminal、capability gateway 与受控 Shell，没有 Node/DSH Agent 进程。
- 候选 DSH `host.listDirectory` 返回对话 cwd `/home/user/workspace/.wangh/chats/<sha256(chat_id)>`；Terminal 在相同 cwd 执行 `pwd`。同一对话连续两次打开复用确定性 terminal ID，关闭后活动 PTY 均归零。
- Workspace 是对话仍驻留时可开关的右侧 details drawer；窄抽屉和移动端改为文件树在上、viewer 在下，PDF/代码 viewer 不再出现 `0px` 宽度。
- 对 1,000 个会话键的 4 Worker 分配实测为 `253 / 247 / 250 / 250`，重复计算完全稳定。该结果验证分片函数和进程数量不会随注册账号线性增长，不等同于生产峰值压力测试。

当前没有 RC.2 候选发布阻断项。完整 Web snapshot replay 仍有 `35` 个旧快照失败：RC.2 已主动修改模式、Workspace 与模型 UI 文案/结构，而旧快照尚未同步；因此本报告只声明最终定向 GUI、Workspace 和候选 E2E 通过，不把完整 snapshot replay 写成全绿。

WanglabAI 已从“OpenWebUI 自己实现 Agent”迁移为以下边界：

```text
OpenWebUI: 展示、用户、权限、模型目录/授权、订阅和计费控制面
WangH:     多租户项目绑定、隔离、配额、Terminal 调度、持久化和结算
DSH:       唯一对话/Agent 运行时及原生前端
Terminal:  按需用户 executor、项目空间和资源执行边界
New API:   权威费用和 provider usage 来源
```

产品对话主路径是：

```text
浏览器 DSH 原生界面
  -> DSH session.prompt
  -> WangH admission / tenant binding
  -> DSH Agent loop
  -> DSH 原生 provider adapter
  -> WangH authenticated relay
  -> New API / provider
```

DSH 负责并保留原生语义：

- conversation、session、branch、profile/preset；
- Agent loop、tool、skill、subagent、terminal/filesystem；
- provider 请求格式、缓存控制、上下文、compaction；
- token usage projection、reasoning、错误和事件；
- 对话、工具卡片、usage、文件树、代码/PDF 预览等原生展示。

WangH 不再实现第二套上下文拼接、缓存、compaction、tool loop 或消息格式。WangH 只补 DSH 不负责的商业控制边界：用户权限、项目/对话绑定、Terminal 容器和 workspace 绑定、2 GiB 配额、资源池、New API receipt 对账、credit 幂等结算、持久化和恢复。

## 1. DSH-first 接口边界

### 1.1 原生 provider 协议

当前 DSH `llm-pi-ai` 原生适配器已经接通以下协议：

| 模型目录协议 | DSH canonical protocol |
|---|---|
| OpenAI Chat Completions | `openai-completions` |
| OpenAI Responses | `openai-responses` |
| Anthropic Messages | `anthropic-messages` |
| Gemini GenerateContent | `google-generative-ai` |

模型目录只负责给出 provider、model、base URL、credential 和协议。运行创建时协议被规范化为 DSH canonical name；随后 DSH 直接构造 provider payload。WangH relay 不重建 DSH 的 messages、tools、cache controls 或 reasoning 字段。

未知的非空协议 fail closed，禁止静默回落为 OpenAI 格式。当前唯一兼容例外是旧 OpenWebUI 模型目录中的空 `api_type`：它暂时映射为 `openai-completions`。彻底移除该例外前，必须先迁移现有空协议模型记录，否则会隐藏已有默认模型。

### 1.2 缓存与上下文

DSH 是缓存和上下文的唯一 owner：

- DSH request cache、provider cache controls 和 cache retention；
- DSH session projection cache；
- DSH compaction-basic 和 tool-result pruner；
- DSH branch/session durable state；
- DSH 原生 `inputTokens/cacheReadTokens/cacheWriteTokens/outputTokens/reasoningTokens`。

WangH 只转发模型目录中明确配置的 provider-neutral cache retention，并保存/展示 DSH 或 New API 返回的结果。不得根据本地 tokenizer 重算权威 token，不得把 cache/reasoning 重复计入 total。

`dsh_web.py` 中的进程内集合仅用于同租户 session/workspace 授权范围，不保存 transcript、provider response、usage 或 compaction 状态，因此不是第二套对话缓存。

### 1.3 接口归属矩阵

浏览器 DSH surface 的请求按以下顺序归属，WangH 不会为 DSH 已有能力另建一套接口：

| 能力 | 首选接口/实现 | WangH 仅补充 |
|---|---|---|
| 对话、分支、队列、断线恢复 | DSH `session.*` / WebSocket event stream | chat 所有权与 session/project 绑定 |
| 模型目录、模型切换、reasoning 档位 | DSH `session.models`、`session.selectModel` | 过滤已授权目录、隐藏 credential、保存租户选择 |
| provider payload、tools、缓存、compaction | DSH 原生 provider adapter 与 agent loop | Relay 注入短期授权和 New API request-id 关联 |
| usage 展示 | DSH 原生 usage projection/`StatsLine` | 读取 New API consume log 做权威结算 |
| 文件树、代码/PDF、workspace RPC | DSH `host.*` / `workspace.*` 与原生面板 | 项目路径、用户隔离、2 GiB 配额和下载认证 |
| 用户、权限、项目、计费 | WangH API | DSH 不提供的商业控制面 |

只有外部兼容客户端才会进入 WangH 的 `/api/v1/responses`、`/api/v1/messages` 或 Chat Completions 适配层；这些端点不会被浏览器 DSH 对话调用，也不拥有 transcript/cache/compaction 的权威状态。

### 1.4 公共兼容 API

仓库仍保留 `/api/v1/responses`、`/api/v1/messages` 和 Chat Completions 兼容入口，供外部客户端使用。它们是协议兼容层，不是浏览器产品对话的主路径：

- DSH 原生浏览器和 native relay 不经过这些转换；
- 兼容层不得拥有 DSH session/cache/compaction 的权威状态；
- 兼容转换产生的 provider estimate 只能审计，不能直接扣费；
- 只有按 `X-Oneapi-Request-Id` 精确关联到 New API consume log 的费用可以结算。

公共兼容 API 目前仍会在边界重建部分 Chat/Responses/Anthropic envelope，因此不能宣称它们是 provider payload 的逐字节透传。后续若不再对外承诺这些兼容端点，可删除；在仍需兼容客户端时，应保留为薄适配层，不能让它们取代 DSH 原生路径。

## 2. 上游同步状态

同步清单：

```text
wangh/deploy/upstreams.json
wangh/deploy/sync-wangh-upstreams.py
wangh/deploy/patches/
```

当前锁定版本：

| source | upstream commit | version | overlay SHA-256 |
|---|---|---|---|
| DSH | `141eb6fef83422698aef7a981029e843e8161534` | `0.1.0-rc.8` | `a52b8cf8eacc5806eca0661da4067f38e14ff0110109e396590e45956e7c729d` |
| Terminals | `f4105f845e98cc29c56dc46a789ca4c6082eea9f` | `0.2.1` | `63ef99cd0024196f867dfcf250319c21757450829bed5177048c1e73fc2f507e` |
| Open Terminal | `c6c2b8274142841184a4287be9b1a62c7ef423a4` | `0.11.35` | `1da4e6823f7de2bada67727c34845166bbedd6695ba82831b7ca9595d7d06505` |

当前同步 manifest 已与 checkout 对齐（最终验证命令见第 10 节）：

```bash
python3 wangh/deploy/sync-wangh-upstreams.py check
python3 wangh/deploy/sync-wangh-upstreams.py verify --offline
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh --offline
```

以后只能通过同步脚本更新 DSH/Terminal 上游，禁止直接覆盖 `wangh/dsh`、手工伪造 manifest 或删除 overlay。
DSH 的 `.dsh-build/` 运行时构建元数据已列入 exclude，避免本地测试生成物造成 overlay 指纹漂移。

## 3. 已完成产品能力

### 3.1 项目、文件夹和对话绑定

已完成一等 Wanglab 项目模型和 UI：

- 创建、列表、编辑、归档、恢复、删除项目；
- 项目 slug、描述、默认模型、默认 preset、配额和状态；
- 对话创建/恢复绑定 `project_id`；
- DSH session、Terminal context、cwd 和 workspace 随项目恢复；
- 项目入口和选择器已接入侧栏/新对话流程；
- 文件请求经过用户和项目边界，不接受任意宿主绝对路径；
- 上传文件默认进入当前项目目录，不要求用户先选择宿主工作目录。

旧 OpenWebUI chat folder 只保留聊天列表兼容语义，不再冒充物理 workspace。

### 3.2 DSH 原生对话和前端

普通对话页面使用 DSH 原生 iframe/surface，不再渲染 OpenWebUI 原始 message tree。已经删除或禁用：

- 工具服务器和 OpenAPI tool server 管理；
- Open Terminal 实验性连接管理；
- OpenWebUI 旧 Agent panel、旧 tools/functions/skills/prompts；
- Pyodide、旧 code interpreter 和旧 workspace 上传旁路；
- OpenWebUI 原始对话消息、tool 卡片和 token 展示主路径。

模型选择由 DSH 原生语义展示并按 provider 分组，例如 OpenAI、Claude/Anthropic、DeepSeek、Gemini 及其下属模型。对话强度与 Agent preset 是两个独立维度：

- Agent preset: Minimal、Standard 两个真实 preset；Standard 的产品显示名为“创造模式”；
- reasoning/thinking strength: 按当前模型实际声明的档位展示并映射到 DSH/provider；
- 不支持 reasoning 的模型不伪造强度档位；
- 未选择模型时不会用通用鲸鱼图标冒充 provider/model 标识。

### 3.3 文件、代码和 PDF

可执行区间的 workspace/file tree、工具执行卡片、代码 diff/read/search/terminal 展示尽量直接使用 DSH 原生组件和语义。项目管理只负责租户绑定和导航，不复制一套文件解释器。

代码和 PDF 预览保留 WanglabAI 壳层需要的认证下载边界；展示风格与 DSH workspace explorer、VS Code 式代码阅读和原生工具卡片保持一致。布局读取 Workspace 组件自身宽度，而不是 iframe viewport：宽抽屉左右分栏，`<= 480px` 的窄抽屉和移动端上下排列，viewer 始终有非零宽度且不制造横向溢出。

## 4. 容量、隔离、配额和资源调度

### 4.1 500–1,000 账号容量模型

RC.2 不再采用“用户登录即启动完整 DSH 容器”的模型。当前运行拓扑是：

```text
1 x OpenWebUI / WangH control plane
4 x WANGLAB_ROLE=dsh-worker       常驻、多会话、共享、热加载
0..N x WANGLAB_ROLE=executor      文件/Shell/Terminal 首次使用时按用户创建
1 x PostgreSQL + 1 x Redis
```

- 注册账号数只增加数据库记录和持久文件，不增加常驻进程；
- 在线浏览、选择模型和普通模型对话复用 4 个 DSH Worker，不创建 executor；
- Session 初次通过 rendezvous hashing 分片，Worker URL 写入 Session context；Worker 列表顺序变化不会改变分配，扩容时已持久化的旧 Session 仍留在原 Worker；
- DSH Worker 只保存 DSH Session/Agent 热状态，不挂载任何用户 HOME 或 Workspace；
- 文件、Shell、Terminal 和需要本地执行的工具通过签名 route 转发到该用户 executor；
- 同一用户并发创建 executor 由 `(user, policy, context)` 锁合并为一次 provisioning；不同对话共享该用户 `default` executor，但 cwd 由服务端按对话或项目派生；
- executor 空闲 30 分钟后删除容器，HOME、runtime state 和 workspace bind mount 数据保留；
- DSH AgentHandle 空闲 10 分钟可从 Worker 内存卸载，待处理消息、审批、用户问题和活跃后台任务会阻止回收；Session 历史不会删除。

默认全局 Agent Run 准入为 64，单用户执行并发为 1。这里的 64 是同时处于运行路径的 Run 上限，不是在线用户或账号上限；20+ 在线用户可以保持浏览和对话 Session，不要求 20 个 DSH 进程。扩容依据应是活跃 Run、Worker event-loop 延迟、executor 冷启动率与 provider 延迟，而不是注册账号数。

### 4.2 用户数据与配额

候选 executor 数据位于 SATA XFS project-quota mount：

```text
/home/SATA/WanglabAI/wanglab-harness-candidate/
  homes/<sha256(user_id)>/
  state/<sha256(user_id)>/
  workspaces/<sha256(user_id)>/
  project-ids.json
```

候选默认：

```text
TERMINALS_AGENT_QUOTA_SCOPE=user-persistent
AGENT_WORKSPACE_QUOTA_BYTES=2147483648
```

同一用户的 HOME、XDG/cache、运行时 state 和 workspace 共用一个 XFS project id 和一个 2 GiB hard quota。目录名中的历史 `state`/`.wangh` 不代表运行一份用户 DSH；RC.2 executor 进程表中没有 DSH。该配额范围替代旧的 workspace-only 声明，用户不能通过 HOME 或缓存绕过 2 GiB hard limit。

已有防护：

- user id 映射为 SHA-256 目录；
- 每用户独立 HOME、runtime state、workspace bind mounts；
- 路径穿越和 symlink escape 拒绝；
- XFS mount/prjquota/SATA 条件缺失时 fail closed；
- `xfs_quota project -s` 只忽略 DSH `node_modules` symlink 的已知 `skipping special file` 告警，真实设备/权限/配额错误仍失败；
- executor 非 privileged、无 Docker socket，不暴露宿主端口；
- 单 executor 上限 4 CPU / 4 GiB、单用户默认并发 1；
- 4 个 DSH Worker 各 4 CPU / 4 GiB，实测空闲 RSS 约 `128–169 MiB`；
- 候选 executor 父 cgroup 为 16 CPU / 32 GiB，实测单个空闲 executor 约 `112 MiB`；该值是 9876 候选保护参数，不是 176 CPU / 1 TiB 宿主的生产容量上限；
- namespace/label 用于候选容器发现和恢复。

PostgreSQL、Redis 和控制面数据库元数据不计入用户 2 GiB 文件配额，需要独立磁盘增长、备份和保留监控。

## 5. Usage 与真实计费

DSH usage 直接读取以下互斥 bucket：

```text
uncachedInputTokens
cacheReadTokens
cacheWriteTokens
outputTokens
reasoningTokens
```

兼容 provider/New API 字段也只做结构化映射，支持 `usage`、`usageMetadata`、`provider_usage`、`providerUsage` 以及 New API `other` 中的已知结构。解析不会递归扫描任意 prompt、错误文本或诊断字符串，避免把普通文本误认为账单。

规则：

- provider/DSH 明确返回的 total 原样保存；
- provider 未返回 total 时不本地合成权威 total；
- reasoning 不重复加入 output/total；
- cache read/write 与 uncached input 分开；
- New API 顶层权威字段优先于嵌套字段；
- 原始 provider usage 和 New API consume log 保留用于审计。

扣费只接受 New API 权威记录：

```text
provider response header X-Oneapi-Request-Id
  -> GET /api/log/token
  -> request id 精确匹配 consume log
  -> quota / 500000
  -> 幂等 credit settlement
```

provider estimate、本地模型价格或无法关联 request id 的 usage 不得直接改变用户余额。重复 receipt 使用稳定 settlement key，不重复扣费。

## 6. 启动、断线与恢复

已完成：

- WebUI 启动时连接 4 个常驻 DSH Worker，模型适配器和 Agent runtime 保持热加载；
- 登录 warmup 只预取控制面/模型元数据，不 provision 用户 executor；真实候选回收 executor 后重新登录，容器数保持 `0`；
- 首次文件、Shell 或 Terminal 请求才解析直接 executor route；同一用户并发请求共用 provisioning lock；
- 空 DSH jobs 也发送权威 `session/jobs: []` baseline，避免新对话等待约 10 秒；
- 空白新对话并行创建轻量 OpenWebUI sidebar row 与 DSH surface；
- iframe 只导航一次，不做重复 fetch 预请求；
- PostgreSQL AgentRun/Event/Session 是 durable recovery boundary；
- local dispatcher 使用 lease、heartbeat、cancel polling 和过期 run recovery；
- DSH session、持久 Worker assignment、branch、project、preset、Terminal context 和 event cursor 可恢复；
- New API pending receipt 可重新 reconcile，settlement 保持幂等。
- 候选 `rollout.sh` 逐个滚动 4 个 DSH Worker，随后更新 WebUI 与 Terminal policy；默认只刷新 idle executor 且 `reset=false`，不删除用户文件。

## 7. 测试证据

测试记录分为“早期分阶段覆盖”和“最终候选回归”。这些集合相互重叠，不能把数字相加，也不能用最终较小的定向集合解释为覆盖倒退。

RC.2 最终候选对应的最后一轮证据：

```text
DSH GUI 全量:                                       287 files, 4,026 passed, 1 skipped
Workspace 聚焦:                                    19/19 passed
WangH model/workspace/executor 聚焦:                56 passed
共享 Worker/dispatcher/route 聚焦:                 21 passed
Terminal idle reaper/quota 聚焦:                   14 passed
Cypress 候选 E2E:                                  4/4 passed, 15s
上游 overlay check + offline replay:               passed
镜像 revision/version/build hash 一致性:            passed
真实候选 Terminal cwd/id/PTY lifecycle:             passed
候选健康、重启数与生产隔离:                         passed
git diff --check:                                   passed
```

上述测试组有交叉覆盖，数字不能相加。此前 RC.1 与 preview 的后端、计费、Responses、usage、配额及 DSH 定向结果继续作为历史证据，但不冒充 RC.2 的单条聚合命令。

上游 DSH 全仓库测试没有被冒充为本版本的聚合通过数字；本版本只记录与 WanglabHarness 产品契约直接相关的 client/host、provider、workspace、usage、UI 和浏览器回归。这样可以把上游 fixture 的环境差异与本次发布的功能证据明确分开。

完整 Web snapshot replay 当前为 `47` 个文件通过、`35` 个失败、`1` 个跳过。失败集中在 RC.2 已改变而旧 expected snapshot 尚未同步的模式、Workspace 与界面文案；因此不得声明完整 Web replay 全绿。与本次改动对应的 DSH GUI、Workspace 聚焦和真实候选 Cypress 均通过。Cypress 通过 `/tmp/wangh-xvfb/usr/bin` 中的 Xvfb 运行，不再沿用 RC.1 的 `Xvfb ENOENT` 结论。

覆盖：

1. 浏览器真实登录，空对话右上角 workspace 与 Terminal 入口存在；
2. workspace 使用右侧抽屉和对话专属默认目录；
3. OpenWebUI 管理模型按管理员标签分组，显示模型头像、模态能力和原生 reasoning 档位；
4. 修改模型 effort 后，新对话重新选择同一模型可恢复上次档位；
5. Workspace 的代码与 PDF viewer 在宽/窄抽屉和 390px 移动 viewport 均保持非零宽度、正确排列且无横向溢出；
6. 普通登录后 executor 仍为 `0`；打开 Terminal 后只创建一个轻量 executor，其中无 DSH；
7. Terminal 在会话 cwd 执行 `pwd`，两次打开复用同一确定性 terminal ID，每次关闭后 PTY 列表归零且 Shell 数量不累积；
8. 1,000 个会话键在 4 Worker 间分布为 `253 / 247 / 250 / 250`，重复选择稳定。

浏览器验收只访问 `http://127.0.0.1:9876`，使用候选测试账号 `wangh-e2e@invalid.test`，不访问生产凭证和生产数据。

候选镜像 `wanglabai:0.6.0-rc.2-05c02ff6fe-20260822075853` 的 OCI revision、`BUILD_HASH`、`WEBUI_BUILD_HASH` 和前端内嵌 hash 均为 `05c02ff6fec495859fefc31c7cbad94c2ca97920`，包版本为 `0.6.0-rc.2`。最后一次真实结果为：

```text
5 个候选应用容器使用同一最终镜像，全部 healthy、重启数 0；
DSH GUI 4,026 项通过，Cypress 4/4 通过；
真实候选验证了共享 Worker、按需 executor、对话 cwd 与 Terminal 确定性关闭。
```

同时已确认候选和生产 `/health` 均返回 `{"status":true}`；生产容器仍为 `wanglabai:0.5.10`，端口仍为 `3001`，重启数为 `0`。验收 executor 已通过候选 Terminal 管理 API 回收，持久 workspace 保留。3 个无容器引用的 RC.2 中间镜像和 Cypress 视频已定向删除；preview、RC.1、最终 RC.2、生产镜像、所有数据卷以及受保护镜像 ID `b133ab28b1e3`、`550dba118f97` 均保留，未执行任何全局 prune。

## 8. 候选部署与生产保护

候选 Compose project 为 `wanglabai-candidate`：

```text
wanglabai-candidate-webui
wanglabai-candidate-dsh-worker-1
wanglabai-candidate-dsh-worker-2
wanglabai-candidate-dsh-worker-3
wanglabai-candidate-dsh-worker-4
wanglabai-candidate-postgres
wanglabai-candidate-redis
```

用户 executor 不是 Compose 基线服务。它只在执行能力首次使用时由 Terminals policy 创建，带有 `WANGLAB_ROLE=executor`、candidate namespace 和用户哈希标签；验收结束后当前数量为 `0`。4 个 DSH Worker 和 executor 均不发布宿主端口，只有 WebUI 通过内部网络访问它们。

只发布：

```text
127.0.0.1:9876 -> candidate webui:8080
```

生产保持：

```text
open-webui
wanglabai:0.5.10
0.0.0.0:3001 -> 8080
```

禁止：

```text
停止/替换 open-webui
修改生产 3001
删除或复用生产 PostgreSQL/Redis/WebUI 卷
docker compose down -v
docker volume prune
docker system prune -a
git reset --hard
git checkout --
```

镜像清理只能先列出所有容器引用的 image ID，再删除无任何容器引用的旧候选 tag 或 dangling layer。禁止全局 prune。

## 9. 收尾状态与生产切换边界

当前不是继续扩功能阶段。DSH-first 对话、项目绑定、共享热 DSH 池、按需用户 executor、2 GiB 持久数据配额、资源边界、New API 权威计费、恢复链路和候选浏览器主路径均已实现并进入 9876 最终候选。

以下内容是生产切换前的破坏性/真实环境验收，不是缺失的产品代码；本轮受“严禁触碰生产 3001、生产容器和数据卷”约束，不能伪装成已经在生产执行：

- 两个真实商业用户的跨项目、跨文件、跨 session、跨 Terminal route 拒绝验收；
- 接近 2 GiB 的真实上传、Terminal 写入、解压和工具生成写满验收；
- 浏览器断网、刷新、SSE/WebSocket 重连期间的真实长 run 验收；
- 20 个以上真实用户同时发起长模型 Run、工具调用和 Terminal 任务的持续压力测试；当前证据验证 64 路准入、单用户串行、1,000 Session 分片和真实单用户生命周期，但不等于生产峰值压测；
- 候选 WebUI/Worker/executor 容器重建但不删卷，以及 CPU/RAM/PID、网络隔离和 executor 冷启动率验收；
- 使用真实计费模型的 image generation/对话分流和 New API 对账验收；
- PostgreSQL、Redis、backup 的容量基线、告警阈值和保留策略演练。

上线监控至少应覆盖每个 DSH Worker 的 event-loop 延迟、活跃 Session/AgentHandle、Run 排队时间、executor 数量/冷启动/空闲回收、父 cgroup CPU/内存压力、PostgreSQL 连接与磁盘、Redis 延迟和 New API receipt backlog。4 Worker 是当前基线，不是永久固定容量；新增 Worker 只承接新 Session，删除或替换已有 Worker 前必须先实现持久 Session migration，当前代码会对缺失的已分配 Worker fail closed，避免静默丢历史。

另外两项属于上线产品决策，而非实现遗漏：迁移旧空 `api_type` 数据后是否删除兼容 fallback，以及公共 `/responses`、`/messages` 是否继续作为商业兼容承诺。

最终运行镜像已经从功能提交 `05c02ff6fec495859fefc31c7cbad94c2ca97920` 构建，OCI revision 与功能源码一致。本报告作为验证记录后置提交，不要求重建功能镜像；后续生产切换仍需单独授权，本轮只保留候选 `9876`。

## 10. 安全复核命令

```bash
curl -fsS http://127.0.0.1:9876/health
docker ps --no-trunc --format '{{.Names}}\t{{.Image}}\t{{.Ports}}\t{{.Status}}'
python3 wangh/deploy/sync-wangh-upstreams.py check
python3 wangh/deploy/sync-wangh-upstreams.py verify --offline
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh --offline
git diff --check
```

最终原则：凡 DSH 已有的对话、协议、缓存、上下文、compaction、usage、工具、workspace 和前端语义，一律优先使用 DSH；WangH 只实现 DSH 没有且商业化必须具备的多租户控制能力。
