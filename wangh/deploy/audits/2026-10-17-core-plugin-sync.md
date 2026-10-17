# 2026-10-17 核心与插件同步

## 来源与范围

以 `7d59e9ff6f627ff326b66a385f5de1f0155cb584` 为本地起点，核对 27 个参考仓库的当前提交及已有本地复用点。`subproject/` 是只读输入，代码与资源更新均落在本地项目。保留 iPhone 启动兼容入口、文件夹共享、对话快路径、模型目录、NewAPI 用量适配、图片读取设置、压缩策略、公式与 Word/PPT 复制以及现有 UI；不进行数据库或会话格式迁移，不修改版本说明文件。

DSH 仍以 `5badb15009ae1756c3afe0ae0cef1faafc290ccc` / alpha.1 为基础做选择性回移。本次比较最新 `687f282e8625` / rc.2 与上次 `86a402200d95`：session、JSONL、Gateway、boot、host、SDK 没有新的业务源码增量，已有并发、迁移校验自然退出、Gateway 活动判断均保留。PTC 新 REPL 协议及更早的 Cordis 生命周期成组变更未单独搬入，不将本地称为整套 rc.2。

## 核心实际更新

| 来源 | 本地采用与兼容处理 |
| --- | --- |
| OpenWebUI `ae6793dd4` | OAuth refresh 按 `client_secret_basic` 使用 Basic header；保留原有 body 认证、scope 和 include-client-id 配置。 |
| OpenWebUI `fd47370e8` | 导入对话时复用现有 helper 建立 `meta.tags` 的用户标签记录，避免只保存标签引用却无法搜索。 |
| OpenWebUI `ba0b2169e` | Excel 预览按工作表实际 range 偏移标注行列，保留现有读取器、预览风格与加载逻辑。 |
| Terminals `9221b3b74951` / 0.2.5 | 首帧认证携带来自 `X-Session-Id` 的 `chat_id`；源路由与真正打包的 runtime proxy 同步。保留本地 SQLite WAL、鉴权、限额、心跳、路径及工作区身份校验。 |
| OpenTerminal `64a03197b76b` / 0.14.1 | `/execute` 返回已解析 `cwd`，有效身份权限检测在不支持相关 API 时回退，并同步上游版本与安全文档；原依赖不变。 |
| DSH `0ae278b935` / `2d7f15a644` | 会话共享终端发现及重连、显式重试、变更协调；保留本地 follow/unary write/resize 协议和 `controllerId` 输入所有权。只增加已有 workspace 的开发依赖与 client TS 引用，无 wire/schema 变更。 |
| Pi `0fbdbd3f8` / `698a2d23b` | 补齐四类有明确字面量证据的网络/网关失败识别，沿用 Harness 已有有界重试。SDK 仍 `maxRetries: 0`，认证、配额、400/413、overflow 优先级不变。 |
| Pi `4dd2b149d` | 三处序列化使用 trim 判断是否存在工具文本，空白输出沿用各协议已有占位规则；图片、错误结果、非空文本原始空白及历史对象保持。 |

DSH 模型命令和侧栏 PTY 通过现有远程 Executor `/executor/v1/{fs,processes,terminals}`，不经过 OpenTerminal `/execute` 或 Terminals `/api/terminals`。两个终端服务新增字段属于上游兼容更新，不能当作当前 DSH 命令提速证据；共享终端发现才是该 DSH 消费路径的更新。

Terminals 与 OpenTerminal 已按明确目标提交完成离线三方 dry-run / update；预览均为 no source changes，证明本地已复制增量与合并结果一致，随后更新 pin 和可重放 overlay。没有手改 commit 记录代替三方同步。Pi 继续固定 AI 0.87.1，完整补丁在原始 npm tarball 上回放，新 SHA256 为 `cdb380eadc81588db8dffbbc03c15a69ee3a5e53315d6a2900c27f8fc0cfbade`。旧 11 个 dist 修改全部保留，八个结果逐字不变，三个只增加对应 trim 判断。实际打包使用干净回放产物，不使用安装目录的旧 patch hash。

## 插件与技能逐项核对

| 项目 | 当前参考 | 处理 |
| --- | --- | --- |
| Context | 0.73.0 / `0cd9762bad1d` | Browser/DNA/Fleet 面板未挂载；本地 RPC、NewAPI 账单、rail、图片缓存和相对 URL 已有对应实现，不增加第二套 loader。 |
| Better Sidebar | 0.28.0 / `83faf7094016` | 新 Git、sidechat、诊断跳转依赖其完整插件栈；本地已有共享文件 scope、首屏 prepare、旧请求取消和预览门控。 |
| Dream Skin | 10.16.0 / `442b9f6cde7e` | 新 require 字面量审计不适用当前未挂载的皮肤 loader，保留本地样式。 |
| Message Rail | 0.1.9 / `c937c4852ac4` | 仅更新兼容声明；本地直接使用宿主 turnOutline，不增加后台历史索引。 |
| Message Copy | 0.2.1 / `9d8595501224` | 上游未变，本地已复用；保留公式 OMML、Word/PPT 富文本、图片与选区复制。 |
| Smart Charts | 8.4.1 / `0595787f346e` | 21 份原资源哈希一致，仅纠正总 README 中过时的来源记录；保留 wrapper、requirements 与默认样式。 |
| Drama Skills | 0.9.0 / `dafe80ee390e` | 补齐漏同步：142 份资源更新、16 份已退役模板移除，新 231 份文件与上游及 manifest 哈希一致。 |
| Rewind | 0.16.0 / `d4062a966f90` | 相对上次只有 manifest/deps/docs/tests 变化，src 无增量；完整插件仍依赖新工作目录协议。 |
| Browser | 0.4.13 / `e8519ee6bf56` | CDP、adoption、bridge 属于未挂载的另一套浏览器，不替换当前 Executor agent-browser。 |
| Univer Office | 0.3.7 / `8f85ce4074fd` | 上游未变，未挂载；保留现有 Office/文件预览，不新增第二套实例。 |
| Notification | 0.1.4 / `675aab9b43d5` | 未挂载，当前没有相应浏览器权限与偏好流程，不随维护更新启用新功能。 |
| dsh-web | 0.4.7 / `dcba3adc0b2d` | 与本地官方同名后缀包是不同实现，remote bridge 不匹配当前 BFF/Worker；其首次升级 prune 滞后也不能当作现成修复。 |
| Tauri Plugins | 0.6.7 / `72f86ecc5583` | 已废弃迁往 Desktop，本地 WebUI 不是 Tauri 宿主。 |
| best-skills | `9aa4e555950d` | 已使用的六套资源及 PPT 转换器没有新增变化；不附带另装一套 Office/PDF 入口。 |
| gongwen-skill | 2.15.0 / `6a41282aa5ae` | 当前复用的规则、模板与新文档 renderer 保留本地作者/参考文字；未复用 parser 的 textboxes/revision 变化不机械覆盖。 |
| open-ppt-skill | 1.1.1 / `066cbc33a5b2` | 72 份设计参考中 71 份一致，剩余文件是已有本地导出范围说明，保留该适配。 |

Drama 0.9.0 已在 10/16 的参考 checkout 中存在，本轮是补齐此前遗漏的活跃 0.8.1 资源，不能宣传为 10/17 新上游提交。脚本与 Dashboard 代码不变；本地 market wrapper 只更新来源版本，模型映射、禁子代理流程、当前工作区和媒体 provider 限制保留。新资源实际 Markdown 链接无断链。构建时先清空镜像内旧 bundled-skills，再复制整树，防止覆盖复制留下已退休模板；不触及用户文件目录。

此前审计引用的 Context `f348196d3ba7` 实为 0.69.1 的图片修复提交，并非 0.72.0 的完整同步基线。本轮将发布基线与该选择性回移来源分开核对，未因版本号混同覆盖本地实现。

## 其他参考实现复核

在核心与插件之外，对下列六个仓库读取了相关提交实现及本地对应路径；不是只记录 HEAD。完整范围与耦合说明见私有 `plugins-other/noncore-reference-review.md`，没有修改这些参考仓库。

| 项目 | 本地比较结果 |
| --- | --- |
| DEEIX-Chat `f548ae024d5a` | 新 HTML 闭合标签处理依赖其 raw HTML/sanitizer 链，本地明确按文字呈现 HTML；Tauri 下载处理不适用于当前 Web。既有摘要/详情拆分可用于后续专项测量，但需要本地事件详情协议。 |
| LiveAgent `85029b5611be` | 相对前次参考无增量，另读已有文本附件、stdio/MCP 和 Markdown 实现；本地已保留单波浪线规则及可见页面计时，不引入另一套 Tauri 上传或协议探测。 |
| OpenCodex `f6fd79ccffe2` | 相对前次参考无增量，另查脚本注入和移动端实现；本地使用既有 DSH iframe generation/授权/版本校验，保留同步 iPhone loader 顺序。 |
| Codex `ce0323f2f2d3` | 大日志按 captured_end 流式物化、typed 技能内容有价值；本地 generation 同时承担压缩帧、identity 和 migration 校验，技能为日志化纯文本，不单独替换读取循环或内容类型。 |
| OpenCode `8c173a8f3805` | 现有本地 generation 连接恢复覆盖同类断连目标；默认 50 条加 cursor 的 Session API 涉及完整 projection、搜索和子树删除，不能仅限客户端条数。 |
| DSH Desktop `2de166e797dd` | 本地已有 reduced-motion scroll follow；Tauri frontend preload、MCP global/profile row scope 与凭证注入不属于当前挂载路径，不移植桌面服务 URL 或绕过授权。 |

## 运行日志触发的本地修复

固定审查窗口为 `2026-10-16 23:23:18–2026-10-17 23:23:18 CST`。当时 WebUI、四个 Worker、两个活动 Executor 及依赖均 healthy，RestartCount 0、OOMKilled false。该状态和受限历史日志不能证明完整历史从未崩溃。

- 一次压缩实际静默 300 秒，上游 received/input/output 均为 0，随后客户端取消。另两次压缩成功，截止时一项仅运行约 25 秒，未判为缺失终态。本轮不将真实静默归为进度 watchdog 缺陷。
- 十次 overloaded 尝试属于两轮，现有重试后均 completed；HTTP 200 / EOF / 零 tokens 不计为模型成功。
- 三组 WebUI `No response returned.` 中两组与 aborted 同时，另一组伴随上述压缩失败。受控 FastAPI + 五层 BaseHTTP 重现了已确认下游断开后内部 CancelledError 穿出、没有 response.start 的路径。修复仅将这类已确认断开在 Responses relay 边界转换为空 499；外部取消、普通 RuntimeError 和半条 SSE 的传输中断保留。不能凭现有日志认定三组全部同因。
- Worker 出现一次下行发送与客户端关闭竞态。gateway 仅在实际 send 周围匹配两种完整的关闭后发送错误并收尾，其他错误继续传播；FIRST_COMPLETED、取消及 gather 两个泵保持。
- 143 条 Executor health 503 属于 19 次启动探测，均在 741–856ms 恢复；17 条 idle 为 30 分钟终端回收，未计作崩溃。另两条 WebUI 已记录 WS 关闭警告与 Worker 事件发生于不同时间，不合并为一个事件。

服务日志不能替代前端首屏体验或测量正常点击延迟。此次未调用付费模型，也未给历史测试/真实用户缺乏标签的请求强行分类。

## 验证与发布

发布构建：`0.8.0-20261017-232735`。

| 已完成的定向检查 | 结果 |
| --- | --- |
| OpenWebUI OAuth、导入标签、历史/文件、relay 与计费 | 208 passed，另 2 subtests passed |
| OpenWebUI Excel、草稿/历史状态、文件编辑预览 | 5 files / 60 passed |
| DSH PTC 现有行为保留 | 3 files / 191 passed |
| Terminal / OpenTerminal / 远程能力链 Python | 82 + 104 passed |
| DSH terminal-controller | 9 files / 190 passed |
| Pi 完整包，干净 patch replay | 20 files / 514 passed |
| Pi 最后追加图片与错误图片断言后的空白输出文件 | 32 passed |
| Context / sidebar / rail / preview 既有本地优化 | 12 files / 216 passed |
| Drama 资源解析、套件结构与交接 | 80 passed |
| Gateway 关闭竞态与取消/错误传播 | 14 passed；旧实现在四个关闭来源/模态组合均失败 |

终端代理的临时 source compiler 图包含所有 160 个文件，入口无诊断但依赖处有 81 项诊断；该临时调用不计作完整类型检查通过。随后集成使用仓库正式 `tsconfig.host.json`、`tsconfig.client.json` 两个 face 分别通过完整类型检查，Host/Client tsdown、DSH Web Vite 6 和 WebUI 前端构建均通过；365 个 client artifact 的官方记录已核对。Pi source/tests 类型检查、聚焦 type-aware lint 与包双语配对已通过。

只读提交检查通过：10 个改动 TS 文件的 staged lint、两份双语配对索引、notices freshness、vendor guard 和 whitespace；lint 保留一个既有测试的 unused-disable 警告。根仓库的 Git hooks 指向 lefthook，但无根配置；直接运行适用的嵌套检查，不对已部署源码执行 `--fix` 或自动暂存。

三类镜像的 WebUI 6,115、Worker 29,337、Executor 484 份文件哈希匹配。实际安装的 Terminals 32 份 Python 文件及 0.2.5 metadata、OpenTerminal 18 份及 0.14.1 metadata 匹配；Worker/Executor 各 481 份技能树精确一致，无退休模板残留。保留 1,153 份旧 WebUI immutable 资源；DSH 同名资源已有相同哈希，无需另加。三类镜像均保留 websockets 15.0.1。实际镜像 iPhone loader 副本和 iframe 注入顺序通过；本轮未另做实体手机登录验收。

隔离镜像检查全部最终通过：三角色 WebSocket 协议、WebUI Responses 传输 10 项、Worker 启动 9 项、Pi 16 项、Responses 3 项、压缩回放 8 项、搜索 6 项、Worker/Executor 各 7 项真实 localhost Gateway 关闭竞态，以及 WebUI 实际安装 runtime terminal proxy 的 3 项认证。均使用 network none、临时本地 fixture，没有挂载生产数据或调用付费模型。搜索检查首次因私有 runner 默认 cwd 不对无法解析包；保留失败日志并改用 `/opt/dsh-runtime` 后通过六项，未将它归为产品错误或重跑已经通过的检查。

本轮不重跑已知失败的全量 Web / HMR，也不继承上次全套 GUI 的通过标志。定向检查和镜像检查不能证明全部历史 GUI 失败、冷启动点击延迟或上游长压缩问题已解决。

## 上线核验

按用户已明确授权的“不用等待闲置，直接更新”，于 `2026-10-17 23:54:51 CST` 完成固定五服务切换；真实切换前为 active_runs 1、unfinished_jobs 0、四 Worker running `[1, 0, 0, 0]`，不将其写成空闲或连接无中断。之前该运行项的压缩已自然成功，耗时约 794.5 秒，随后继续请求；这项长请求体验限制未被本轮同步消除。

| 角色 | 新镜像 ID |
| --- | --- |
| WebUI | `sha256:02fc8f5c172c700992fb50e8268b62ffe53e18d17d51542903c0adaa6e0b6313` |
| Worker | `sha256:d0a8efbbfffb3fad841b627e685e06e1cb9d64730b6f4b87a426f4cabd054180` |
| 后续新建 Executor | `sha256:9f122e851de6c9861e129ee071d2c0a04e322ceabd03075eae2d118057d6faed` |

localhost:3001 与 `https://seuai.chat/api/version` 均返回上述 build_hash/deployment_id；五服务 healthy。实际 WebUI 6,115 文件、四 Worker 各 2,143 份选定运行文件哈希全部匹配。固定 mount、Memory/MemorySwap 与原值逐项相同；compose 仅变动五个镜像字段及未来 Executor 的两个镜像配置字段。切换时两个运行中的 Executor 的 container ID、image ID、StartedAt 完全保留；没有重建它们，因此旧 Executor 不会被描述为已升级 OpenTerminal 0.14.1。

新启动日志窗口为各服务 StartedAt 至 `2026-10-17 23:57:07 CST`。五服务 RestartCount 0、OOMKilled false，未发现新的 ASGI、断言、WebSocket 关闭/重连异常。四 Worker 的该窗口 Docker 日志均为零行，该事实本身不能证明所有内部请求没有问题。

保留并核对了两类记录：新 Executor 的三次 `/files/list` 404 对应尚不存在的私人对话/通用目录，真实接口存在且返回 Directory not found；调用方沿既有空目录处理，随后文件列表与 overview 均 HTTP 200。WebUI 转发日志与 Executor 是相同三次请求，不加成六次。OpenTerminal 的 batch API 真实存在；继续追查发现本地 WebUI 精确白名单遗漏 `files/list/batch`，导致请求在 WebUI 就被拒绝而始终进入逐目录 GET 回退。这是独立的批量优化失效，不能解释成 OpenTerminal 新旧 API 不兼容。Postgres 有一条 `FATAL: connection to client lost`，属于连接级错误，进程仍 healthy 且没有重启；只能与切换时间关联，未证实具体连接来源。新 Executor 的八条 health 503 属于一次启动探测，849ms 后恢复 200。

`23:55:45 CST` 自然新建的 Executor 已使用本轮镜像并 healthy，验证了未来创建配置实际生效。两个切换前运行的旧 Executor 身份保留；更早快照中的第三个 Executor 在切换前已不在运行清单，未将其缺席归因于本次更新。上述数分钟启动观察不替代长时间运行或用户点击延迟验收。

参考快照、逐项矩阵、定向原始日志与限制位于 `/home/wanglab/.cache/wanglabai/investigations/20261017-upstream-sync/`；构建证据位于 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261017-232735/`。最终提交与源码完整性清单保存在私有发布记录，避免提交文件自引用哈希。

## 文件列表批量请求追加修复

复用现有精确白名单，补入 `files/list/batch`，让已有批量操作实际到达 OpenTerminal，避免每次都回退为逐目录 GET。旧 Executor 的回退、服务端派生的用户身份与密钥保持；相似路径 `files/list/batch-extra`、`files/list/batch/extra` 仍在访问上游前拒绝。不新增公开路由，不在读取时创建目录。

旧实现的定向检查为 2 failed、11 passed；修后执行器及代理链 107 passed，现有工作区与旧版回退检查 4 passed。追加构建与第一轮冻结的 19,816 份产品输入比较，仅上述 router 和现有测试两文件变化。实际 WebUI 镜像的精确路径、非法路径拒绝、GET/POST 单次转发与身份保持共 6 项通过；6,259 份打包文件哈希、Terminals 0.2.5 的 32 份 Python 文件、websockets 15.0.1 和 iPhone loader 顺序均通过，保留 1,297 份旧 immutable 资源。Worker/Executor 使用第一轮实际镜像证据，不将其记录为本轮重复执行。

于 `2026-10-18 00:15:26 CST` 完成 WebUI 追加上线，最终 build_hash/deployment_id 为 `0.8.0-20261018-000730`，镜像为 `sha256:d5982e54cf343eb2d8fad32d35da9f3369b57d7186f8dfa51e76ae53ea2fe07c`。候选 compose 严格只改 `services.webui.image`；Worker 与新建 Executor 的镜像配置保持第一轮版本，运行中的 Worker 和 Executor 的容器 ID、image ID、StartedAt，以及固定服务挂载、Memory/MemorySwap 均逐项核对。真实切换观察为 active_runs 0、unfinished_jobs 0，沿用用户已有的立即更新授权，没有增加空闲等待。localhost 与公网版本一致，活体 6,259 文件哈希匹配，固定五服务 healthy。

追加启动日志只各读取一次，窗口为 `2026-10-18 00:15:14.881–00:16:14.881 CST`，状态抓取于 `00:17:02 CST`。WebUI 366 行中 298 条 HTTP 访问均为 200，未见 ASGI、traceback、断言、WebSocket 握手/重连/关闭竞态、4xx/5xx 或 WARNING/ERROR/FATAL 类别；同期 NewAPI 16 行、Redis 5 行、Postgres 0 行，未见所筛查的依赖连接错误。WebUI healthy、RestartCount 0、OOMKilled false，四 Worker 与两个当时已有 Executor 的 ID、image ID、StartedAt 全部保持且健康。两个 Executor 分别沿用本轮 `232735` 和较早 `041820` 镜像，不将后者写成已升级。该 60 秒窗口与 HTTP 200 不能证明长期稳定、用户连接从未中断、模型输出成功或浏览器首屏延迟改善，详见私有 `runtime-audit/followup-postdeploy-report.md/json`。

追加构建、源码差异、镜像检查、切换与活体证据位于 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261018-000730/`；两个发布记录共同保留完整构建及上线过程。提交使用 `LEFTHOOK=0`，原因是根目录没有 lefthook 配置，适用的嵌套只读检查已直接执行；不允许 hook 自动修正已经验证并上线的源码。
