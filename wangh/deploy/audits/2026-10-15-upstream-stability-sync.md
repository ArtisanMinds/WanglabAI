# 2026-10-15 上游同步与连接稳定性修复

## 已上线结果

- 版本：`0.8.0`；部署标识：`0.8.0-20261015-041820`。
- 生产 WebUI 与四个 Worker 已切换到新镜像；本地与公网版本接口返回相同部署标识。
- 新 Executor 镜像已配置给后续创建的执行器。部署前活动 Executor 快照为空；部署流程不删除已有执行器或持久卷。
- 保留主对话、上传文件、工作区、持久挂载及上一版回退镜像。没有数据库或会话格式迁移。
- `subproject/` 仅作为只读参考，没有写入；没有修改 `VERSION_NOTES.md`。

## 上游同步范围

参考 DSH `0.2.1-alpha.3`，修订 `571902028a75c64c1d767f4ae5fd099485f0ddf0`。本地继续使用 `5badb15009ae1756c3afe0ae0cef1faafc290ccc` 基础上的现有定制与选择性回移，没有宣称整套升级到 alpha.3。

| 来源 | 回移修订 | 本次行为 |
| --- | --- | --- |
| DSH JSONL persistence | `6aa157a05a` | 会话目录、头部、stat、编码与指纹读取使用共享并发预算；`listConcurrency` 为正整数，默认 3，与 `lookupConcurrency` 分离。保持顺序、首个错误、取消与迁移语义。 |
| DSH session-reference | `768473d755` | 一次引用标签查询只解析一次相关服务，避免每个候选重复查找。32 个冷候选的服务查找由原实现推导的 96 次减少为实测 3 次。 |
| DSH gateway | `898ed6d192`、`e0b1ba7412` | 收到帧、Pong，以及发生排队后完成的下行写入均证明连接活动，避免拥塞时误判掉线；立即完成的本地写入不能掩盖真正失联。保留原心跳频率。 |
| Pi | `87f9a36419`、`63035734f` | 最终工具参数严格解析完整 JSON；同一 delta 中先处理 reasoning，再处理内容及工具调用。保留已有流结束、用量、Unicode、读图与性能补丁。 |
| OpenWebUI | `c92bc089b` | Socket.IO 每次握手从当前 `localStorage.token` 读取认证信息，避免同一个 socket 重连时使用旧登录令牌。 |

Pi 仍固定在 `0.87.1`，补丁完整应用于原始 npm 包并核对最终十个 dist 文件。最终参数异常保留完整诊断，不会退化成 `{}` 或仅使用有效的流式前缀；同轮其他有效工具调用仍可执行。

本次没有增加 JS 依赖。JSONL 并发复用现有 `p-limit 7.3.3`。配置目录与中英文包文档同步生成，DSH 本地 overlay 已离线记录和重放验证。

### 插件与其他参考项目

| 已核对项目 | 版本或修订 | 本地处理 |
| --- | --- | --- |
| Context | `0.71.0` | 本地已有 provider 结算锚点、NewAPI 用量与账单适配；保留本地 16,384 reserve 和绝对阈值，不覆盖为上游 65,536。 |
| Better Sidebar | `0.26.0` | 核对目录批量读取、错误预算与 heading anchors；其新目录 API 不能直接替换本地 BFF/Executor 路由。 |
| Dream Skin | `10.14.3` | 新变更多为发布检查；本地已有 10.13 的相关 attrs，不重复挂载完整皮肤运行时。 |
| Rewind | `0.16.0-alpha.1` | 新 working-directory API 依赖配套协议，未单独替换当前实现。 |
| Smart Charts | `8.4.1` | 21 个脚本、引用与资源文件均与新 checkout 一致。 |
| Drama Skills | `0.8.1` | 247 个 skill 文件均与新 checkout 一致；后续差异为文档与发布流程。 |
| Message Rail / Copy | `0.1.9` / `0.2.1` | 无需新增运行实现；本地已有。 |
| Browser / Univer / dsh-web | `0.4.8` / `0.3.7` / `0.4.6` | 当前未挂载，不为本次任务新增未使用的插件栈。 |
| Desktop / OpenWebUI / OpenCode | `2fc69990` / `bd495677` / `13afea6a` | 核对新 checkout；OpenWebUI 当前令牌握手修复已回移。 |
| DEEIX | `0.4.4`，`ea5fa8a…` | 摘要先行、按需获取详情需完整历史协议与 payload 测量；仅延迟挂载轨迹不等价，本次未添加第二套加载器。 |
| LiveAgent / Terminal | 当前参考未变 | 保留本地实现及部署版本。 |

以下耦合更新未直接覆盖现有代码：

- alpha.3 的 Peer/Remote/Typert 涉及协议、元数据与新增必需会话事件。约 3,084 个文件发生变化，Session v4 格式相同不代表旧读取器支持新增事件。
- token-meter 的 `33c37200f8` 有界 checkpoint 投影需要同步 registry 与 producer；本地未计量 assistant 编辑及 checkpoint/tail 重放不能仅改消费端。

## 日志确认的问题与修复

### WebSocket 背压关闭断言

Worker 4 在 `2026-10-15 01:03:34 CST` 出现 `websockets.legacy.protocol._drain_helper` 的 `AssertionError`。应用写入被背压阻塞，同时对端 close 使协议 reader 写 close frame，两条路径共用单个 drain waiter。

原装 Worker `17.1`、WebUI `16.1.1`、Executor `16.0` 的 websockets 均没有旧版 drain lock；在真实 localhost socket 中复现了同一断言。`15.0.1` 保留该锁，实际安装的依赖约束均接受该版本，因此三个角色精确固定为 `websockets==15.0.1`。保留 Uvicorn `0.41.0` 的现有 auto/legacy 后端；没有通过吞异常或切换 SansIO 改变流控与心跳语义。

基础镜像中定向安装使用 `--no-deps`；安装前后 distribution inventory 证明只改变 websockets。最终新镜像再次验证版本、背压关闭、文本/二进制、headers、deflate 与双向心跳，WebUI 另验证 Socket.IO/Engine.IO。

### 服务忙与正常回复被误判

- 诊断 `The service is busy. Please retry later.` 原先被归为不可重试 `PI_AI_ERROR`。现在完整、狭窄匹配此类 busy 模板并归为 `SERVER`，沿用现有有界重试；认证、额度、限流及无效请求的分类优先级保持不变。
- 两条正常 Responses 结束后，被本地 `isContextOverflow` 根据用量转换成失败：输入/输出分别为 `962101/27074`、`334981/774`。现在仅在 `stopReason === 'error'` 时执行该失败判断；成功的 `stop`、`length`、`toolUse` 保持成功结束及原始 usage。明确的上游上下文错误仍按原流程恢复。
- 这些样本同时高于本地 alias 的 256,000 和 Pi catalog 的 272,000，修改 catalog 无法解释用量；没有 cache-write 重复计数证据。上游计量是否累计或异常尚未确认。本次没有改上下文窗口、压缩阈值、图片策略或账单数据。

### 日志覆盖与不能混算的记录

读取四个 Worker 的近期原生日志及 NewAPI 记录。24 小时原生样本含 140 个新 turn/start：120 completed、15 aborted、2 interrupted、3 error；26 个 retry 属于 18 轮。fork 继承事件已排除。前一版最近启动后样本为 13 轮，10 completed、3 aborted，没有 error/TIMEOUT/TRANSPORT。

- 47 行 HTTP 503 是动态 Executor 启动的内部 `/health` 探测，6 次 burst 均在约 0.75–0.86 秒恢复 200，不能计为用户请求 503。
- 8 条 timeout 是 30 分钟终端空闲回收。
- 5 条 send-after-close 表示关闭竞态，不能计作进程重启。
- 未发现当前容器 OOM 或重启证据。旧容器日志、Docker event 缓存与宿主受限日志不能覆盖完整 24 小时，因此没有宣称整个窗口从未崩溃。
- 上游 500/524、主动取消与流截断按请求及原生语义分别核对；HTTP 200 或 `ok/eof` 不等于模型任务成功，也不将重叠日志行数相加为独立失败量。

## 构建与验证

| 聚焦回归范围 | 结果 |
| --- | --- |
| Gateway | 98 passed |
| JSONL / session-reference | 327 passed，1 个已有 skipped |
| Pi adapter | 241 passed |
| 发布约束 | 114 passed |
| WebUI auth/startup | 22 passed，另有 11 个编译后的启动/释放场景通过 |
| Python WebSocket 协议 | 8 passed |
| Config / subagent composition | 17 passed |
| 合计 | 827 passed，1 skipped |

另外完成聚焦 lint、类型检查、中英文文档配对、配置 freshness、DSH Host 构建、Client 类型检查、根 WebUI 构建、Pi 原始 tarball 补丁应用与 overlay 重放。

此前四项发布 manifest 约束已修复：connection 标准 `lib/types` JS/声明发布、primitives CSS 与 copy license/preview worker 资产顺序、现有 lazy chunk 的精确检查范围；五个缺失/非所属资产回归在旧实现失败，新实现通过。配置生成所需 `ParentProviderRoute` 改为直接从定义包 type-only 导入。

最终镜像验证包括隔离 Worker 的认证、页面、会话创建/改名/列表/历史/搜索/WS，Executor 非特权 readonly HOME 入口、能力认证与 Chromium JS。实际 Node `22.23.2` 中验证 8 个新 Pi 场景及 3 个既有 Responses 结束场景。没有使用生产模型请求替代协议验证。

打包文件哈希核对：WebUI 5,682，Worker 29,156，Executor 500；上线后核对 WebUI 5,682 及每个 Worker 的 1,858 个运行文件。保留 Terminal `0.2.4` / `0.14.0`。

隔离 Worker 启动 1.499 秒、Executor 启动 1.447 秒仅是打包入口验证，不能当作用户点击新建/历史对话的端到端延迟。全量 GUI 未重跑。

### 已记录的既有未通过检查

`gen-third-party-notices.ts --check` 仍因客户端 bundle purity 的既有未解析导入失败：`@deepseek-ai/dsh-typert-protocol` in `@deepseek-ai/dsh-api-gateway`。相关 client/config/protocol 输入与本次开始时 HEAD 相同，已保存哈希证据；本次没有新增 JS 依赖或许可证。保留经验证的原有客户端 bundles，不能将此全局检查计为通过。

## 生产核对与证据

新 Worker 于 `2026-10-15 04:37:54 CST` 启动，WebUI 于 `04:38:00 CST` 启动。`04:40:53 CST` 的启动日志核对显示五个服务均 healthy、RestartCount=0、OOMKilled=false；WebUI 177 行日志无 ERROR、traceback、断言、WS 握手超时、remote-stream-failed 或 HTTP 5xx。Worker Docker 日志与原生日志目录在该时刻为空，不能据此断言后续运行无错误。`04:44 CST` 再次核对五服务状态一致。

| 角色 | 新镜像 ID |
| --- | --- |
| WebUI | `sha256:16742631eac35f296de8a7f8fca5e675f48fbab99377316be02095db60ab89be` |
| Worker | `sha256:83a0a3725a21a7389bf86fbadbc9052e98b8772b6b3d0109a0a3137d25aaea15` |
| Executor | `sha256:68827cb36e4f298dcefba70f86bc72ac739279e3e41a1602c18b374eb63d5ca6` |

完整脱敏构建、验证、启动核对及上一版 compose 位于：

- `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261015-041820/`
- `/home/wanglab/.cache/wanglabai/investigations/20261015-upstream-stability/`
- `/home/wanglab/.cache/wanglabai/investigations/20261015-listing-label-perf/`
- `/home/wanglab/.cache/wanglabai/investigations/20261015-socket-current-auth/`

审计基线提交：`45696ba52ae394f14b520a358628861996e985be`。本次修改通过单独提交保存；最终提交与源码完整性清单记录在私有发布 `release.json` 和 `source-integrity-final.json`，避免在被提交文件中写入循环依赖的提交哈希。
