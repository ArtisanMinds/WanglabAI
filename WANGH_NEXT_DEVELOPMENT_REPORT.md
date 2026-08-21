# WanglabAI / WangH / DSH 开发交接报告

**报告日期:** 2026-08-22<br>
**候选地址:** `http://127.0.0.1:9876`<br>
**生产地址:** `http://127.0.0.1:3001`（禁止触碰）<br>
**候选镜像:** `wanglabai:0.6.0-rc.1-bf6de76c1-202608220015`<br>
**候选镜像 ID:** `sha256:736468e30aa249036358da2660f03bcffc1cca66fdbdafdff1ddc6f391d3c5f6`<br>
**候选状态:** WebUI 与候选 Agent 均 healthy<br>
**浏览器验收:** 仓库 Playwright `1.61.1` + Chromium 无头验证通过；Cypress 因宿主机缺少 `Xvfb` 未启动<br>
**候选 Agent 策略:** `wanglabai:0.6.0-rc.1-bf6de76c1-202608220015`（持久化 HOME/DSH state/workspace 绑定保持不变）
**本次候选滚动:** WebUI image 与 Terminal policy image 已同步；候选 Agent 使用 RC.1 镜像，生产/独立旧容器镜像未触碰。
**实际运行态:** 候选 WebUI 与 1 个按用户隔离的常驻 Agent 容器均 healthy；Terminal 控制面最终只存在该用户的 `default` context，候选数据库中的活动 `AgentRun`/`AgentJob` 均为 `0`。
**源码冻结:** `0.6.0-rc.1` 提交 `bf6de76c1` 直接建立在不可变 preview 提交 `4394fa644` 上；没有 amend、覆盖或移动旧版本。
**Git 交付态:** RC.1 源码、vendor overlay 和发布元数据已独立提交；本报告作为后续验证记录单独提交，不改变 release commit。

## 0. 当前结论

### 0.1 最终验收（2026-08-22）

- 模型选择器只投影 OpenWebUI 管理员启用且当前用户有权访问的模型；实测按 `China / Claude / Openai / Grok / Google` 管理员标签分组。
- 模型行和回复使用 OpenWebUI 模型头像；模型简介位于空对话标语下，选择菜单保留悬浮简介与输入模态 icon，不再显示冲突的默认 `W` 标识。
- `Claude opus 4.8` 实测提供 `Off / Minimal / Low / Medium / High / Xhigh / Max`；不提供 `Default`，首次从有效档位规则化随机选择，后续按用户和模型恢复上次选择，已验证 `High` 跨新对话持久化。
- DSH `session.create`、`session.models` 和 `session.selectModel` 使用模型声明的 OpenAI Chat、Responses、Anthropic Messages 或 Gemini `v1beta` 协议，不由 WangH 重拼 provider payload。
- DSH `agentPreset.list` 已实测只返回 `minimal / standard / creator`，顺序固定，且不允许自定义 preset。
- 兼容 API 仍可携带请求级 `reasoning_effort`；浏览器 DSH 对话的强度选择只走 DSH `session.models` / `session.selectModel`。
- 候选地址为 `http://127.0.0.1:9876`；生产 `3001`、生产容器和生产数据卷未触碰。
- 候选 DSH `host.listDirectory` 返回对话 cwd `/home/user/workspace/.wangh/chats/<sha256(chat_id)>`；Terminal 使用同一用户 `default` context 在该 cwd 执行 `pwd`，并完成临时文件写入、读取、删除。

当前没有 RC.1 发布阻断项。已知残余是生产 bundle 禁用 node HMR 时，正确的 scoped endpoint `/api/v1/wanglab/dsh/plugins/events` 返回 `404`；这是开发热更新能力缺失，不是旧根路径回归，若后续修复必须进入新的语义版本提交。

WanglabAI 已从“OpenWebUI 自己实现 Agent”迁移为以下边界：

```text
OpenWebUI: 展示、用户、权限、模型目录/授权、订阅和计费控制面
WangH:     多租户项目绑定、隔离、配额、Terminal 调度、持久化和结算
DSH:       唯一对话/Agent 运行时及原生前端
Terminal:  每用户隔离容器、项目空间和资源执行边界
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
| DSH | `141eb6fef83422698aef7a981029e843e8161534` | `0.1.0-rc.8` | `416be37fa027a8cc14194ed30c60d44893fe4406e079a4a64491604f66be1c64` |
| Terminals | `f4105f845e98cc29c56dc46a789ca4c6082eea9f` | `0.2.1` | `f7c17b6183cf2f5558a0603154e978741b716f6fc745ae0fed0bc2e097c2e8ac` |
| Open Terminal | `c6c2b8274142841184a4287be9b1a62c7ef423a4` | `0.11.35` | 见 `wangh/deploy/patches/open-terminal.json` |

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

- Agent preset: Minimal、Standard、Creator；
- reasoning/thinking strength: 按当前模型实际声明的档位展示并映射到 DSH/provider；
- 不支持 reasoning 的模型不伪造强度档位；
- 未选择模型时不会用通用鲸鱼图标冒充 provider/model 标识。

### 3.3 文件、代码和 PDF

可执行区间的 workspace/file tree、工具执行卡片、代码 diff/read/search/terminal 展示尽量直接使用 DSH 原生组件和语义。项目管理只负责租户绑定和导航，不复制一套文件解释器。

代码和 PDF 预览保留 WanglabAI 壳层需要的认证下载边界；展示风格与 DSH workspace explorer、VS Code 式代码阅读和原生工具卡片保持一致。

## 4. 隔离、配额和资源调度

候选 Agent 数据位于 SATA XFS project-quota mount：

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

同一用户的 HOME、XDG/cache、DSH state 和 workspace 共用一个 XFS project id 和一个 2 GiB hard quota。该范围已经替代旧的 workspace-only 声明，用户不能通过 HOME 或 DSH state 绕过 2 GiB 配额。

已有防护：

- user id 映射为 SHA-256 目录；
- 每用户独立 HOME、DSH state、workspace bind mounts；
- 路径穿越和 symlink escape 拒绝；
- XFS mount/prjquota/SATA 条件缺失时 fail closed；
- `xfs_quota project -s` 只忽略 DSH `node_modules` symlink 的已知 `skipping special file` 告警，真实设备/权限/配额错误仍失败；
- Agent 容器非 privileged、无 Docker socket；
- 单用户 4 CPU / 4 GiB、默认并发 1；
- 共享候选池 16 CPU / 32 GiB；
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

- 登录后后台预热用户隔离 Agent 容器；
- 空 DSH jobs 也发送权威 `session/jobs: []` baseline，避免新对话等待约 10 秒；
- 空白新对话并行创建轻量 OpenWebUI sidebar row 与 DSH surface；
- iframe 只导航一次，不做重复 fetch 预请求；
- PostgreSQL AgentRun/Event/Session 是 durable recovery boundary；
- local dispatcher 使用 lease、heartbeat、cancel polling 和过期 run recovery；
- DSH session、branch、project、preset、Terminal context 和 event cursor 可恢复；
- New API pending receipt 可重新 reconcile，settlement 保持幂等。
- 候选 `rollout.sh` 同步 WebUI image 与 Terminal policy image，默认只刷新 idle Agent 且 `reset=false`，避免控制面升级后用户仍运行旧 DSH host。

## 7. 测试证据

测试记录分为“早期分阶段覆盖”和“最终候选回归”。这些集合相互重叠，不能把数字相加，也不能用最终较小的定向集合解释为覆盖倒退。

RC.1 最终候选对应的最后一轮证据：

```text
WangH 后端聚焦测试:                                 28 passed
DSH UI/layout/HMR/model/workspace tests:             58 passed
RC.1 镜像构建与版本一致性:                          passed
候选 WebUI/Agent health:                            passed
Playwright 1.61.1 + Chromium 无头验收:              passed
真实候选 workspace + Terminal pwd/open/close:       passed
git diff --check:                                   passed
Cypress 候选 E2E:                                   blocked (spawn Xvfb ENOENT)
```

此前分阶段累计还执行过后端完整/定向 `390 passed`、Harness relay/workspace/storage `109 passed`、New API/relay billing/Responses `30 passed`、usage/New API `35 passed`、DSH/protocol/cache `34 passed`、配额专项 `12 passed` 和 DSH 产品定向 `680 passed`。这些数字保留为历史覆盖证据，不代表一条最终聚合命令。

上游 DSH 全仓库测试没有被冒充为本版本的聚合通过数字；本版本只记录与 WanglabHarness 产品契约直接相关的 client/host、provider、workspace、usage、UI 和浏览器回归。这样可以把上游 fixture 的环境差异与本次发布的功能证据明确分开。

仓库 Cypress 13.15.0 候选 E2E 已尝试，但宿主机没有 `Xvfb`，启动阶段返回 `Error: spawn Xvfb ENOENT`。因此本轮没有沿用 preview 的 `4 passing` 作为 RC.1 结果，而是使用仓库 Playwright 1.61.1 和 Chromium 无头完成同一候选地址的浏览器验收。

覆盖：

1. 浏览器真实登录，空对话右上角 workspace 与 Terminal 入口存在；
2. workspace 使用右侧抽屉和对话专属默认目录；
3. OpenWebUI 管理模型按管理员标签分组，显示模型头像、模态能力和原生 reasoning 档位；
4. 修改模型 effort 后，新对话重新选择同一模型可恢复上次档位；
5. Terminal 打开后在会话 cwd 执行 `pwd` 并可关闭，已有用户 Agent/Terminal 容器被复用，没有为每个对话创建常驻容器。

浏览器验收只访问 `http://127.0.0.1:9876`，使用候选测试账号 `wangh-e2e@invalid.test`，不访问生产凭证和生产数据。

候选镜像 `wanglabai:0.6.0-rc.1-bf6de76c1-202608220015` 的最后一次真实结果为：

```text
后端 `28 passed`，DSH UI `58 passed`，Playwright 浏览器验收通过；真实候选验证了管理员模型目录、标签分组、reasoning、头像、选择持久化、对话 cwd 与 Terminal 生命周期。
```

同时已确认候选 `/health` 返回 `{"status":true}`；生产容器仍为 `wanglabai:0.5.10` 且 3001 端口映射未改变。镜像审计没有发现可安全删除的 dangling image：唯一无标签镜像仍被健康容器引用；preview、RC.1、生产镜像和所有数据卷均保留，未执行全局 prune。

## 8. 候选部署与生产保护

候选 Compose project 为 `wanglabai-candidate`：

```text
wanglabai-candidate-webui
wanglabai-candidate-postgres
wanglabai-candidate-redis
```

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

当前不是继续扩功能阶段。DSH-first 对话、项目绑定、用户隔离、2 GiB 持久数据配额、资源边界、New API 权威计费、恢复链路和候选浏览器主路径均已实现并进入 9876 最终候选。

以下内容是生产切换前的破坏性/真实环境验收，不是缺失的产品代码；本轮受“严禁触碰生产 3001、生产容器和数据卷”约束，不能伪装成已经在生产执行：

- 两个真实商业用户的跨项目、跨文件、跨 session、跨 Terminal route 拒绝验收；
- 接近 2 GiB 的真实上传、Terminal 写入、解压和工具生成写满验收；
- 浏览器断网、刷新、SSE/WebSocket 重连期间的真实长 run 验收；
- 候选 WebUI/Agent 容器重建但不删卷，以及并发、CPU/RAM/PID、网络隔离和压力验收；
- 使用真实计费模型的 image generation/对话分流和 New API 对账验收；
- PostgreSQL、Redis、backup 的容量基线、告警阈值和保留策略演练。

另外两项属于上线产品决策，而非实现遗漏：迁移旧空 `api_type` 数据后是否删除兼容 fallback，以及公共 `/responses`、`/messages` 是否继续作为商业兼容承诺。

本次源码收口提交已完成；若要求 OCI `revision` 与该 commit 完全一致，再从该 commit 重建一次候选镜像。后续操作继续只允许候选 `9876`，不得切换生产。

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
