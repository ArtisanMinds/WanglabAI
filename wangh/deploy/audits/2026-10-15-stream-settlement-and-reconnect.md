# 0.8.0：流式结束、重连超时与搜索线程修复

生产构建：`0.8.0-20261014-232935`。WebUI 与四个 DSH Worker 已部署；保留 `wanglabai-executor:0.8.0-20261013-224151`。本地与公网 `/api/version` 返回相同版本、构建号和部署号。

## 已确认的现象

10 月 14 日的一次 Responses 请求在 21:00:49 输出正文后，上游记录了 `unexpected EOF`、scanner 错误和截断 JSON。原生运行直到 21:11:15 才触发配置为 300000 ms 的流空闲超时，重试后在 21:13:01 完成。同一时间段 Worker 记录了 51 次 WebSocket 连接超时；事后数据库中的运行和会话均已结束。

同步 SQLite 搜索重建会占住 Host 事件循环，能够延迟心跳、HTTP 和超时回调。事件中 134 个会话的索引 generation 与写入时间支持这一候选原因，但现有日志不能证明是哪一次索引调用阻塞了该请求。以下修复各自覆盖独立复现的缺陷，不把正文结束视为完整响应结束，也不宣称已确定所有历史延迟的唯一原因。

## 改动

- 在既有 Pi `0.87.1` 补丁中，收到 `response.completed` 或 `response.incomplete` 后结束迭代，关闭 HTTP reader；保留终止原因、工具参数和最终 usage。截断 JSON、缺少终止事件和仅完成文本块仍按原有错误或超时处理。
- WebSocket 任一转发方向结束时，先通知浏览器连接丢失，再等待流清理。浏览器在握手完成前离开时，取消并回收上游握手，包括刚完成的连接，避免废弃连接继续占用资源。
- 沿用客户端已有的 15 秒 readiness timeout 和带抖动的重连，以及服务端 12 秒握手超时、30 秒心跳。重连重新读取 control baseline 并恢复状态，不重发用户命令。
- SQLite 连接、FTS 查询、文档提取、指纹计算和索引事务由一个持久 Worker 拥有；原有串行队列、权限筛选、revision、generation 和 cursor 语义保留。取消通过共享标志传播，事务回滚后才释放队列，失败和重试会释放暂存文档。
- 增加独立线程构建入口 `lib/worker.cjs`，仅为该包开放精确的发布文件规则；沿用已有纯文档投影代码。部署验证脚本使用当前 `session/list` 参数名并实际发起搜索，验证线程入口能够加载。
- 重新记录并离线重放本地 DSH overlay；锁定的 upstream commit 保持 `5badb15009ae1756c3afe0ae0cef1faafc290ccc`。

搜索读取的部分源数据校验和结构化克隆仍发生在 Host；取消不能中断正在执行的单个 SQLite statement，需等待其返回后回滚。数据库 schema 与持久化格式没有变化。

## 实际验证

| 检查 | 结果 |
| --- | --- |
| Responses completion、adapter、tool arguments、native compaction | 82 项通过 |
| Python RPC transport 与 v4 wire | 87 项通过 |
| Gateway、journal、Connection 与 generation | 206 项通过 |
| SQLite、query、Worker | 78 项通过 |
| 搜索 Loader 加载路径 e2e | 2 项通过 |
| workspace constraints 脚本行为 | 109 项通过 |
| WebUI 构建、DSH Host 类型检查与构建、Client 类型检查 | 通过 |
| 定向 lint、双语 README 配对、diff whitespace | 通过 |
| 完整 Pi 补丁在干净固定版本上检查并重放 | 通过 |
| DSH overlay 离线重放 | 通过 |

实际新 Worker 镜像在 Node `v22.23.2` 中通过启动、健康、认证、页面、会话创建、改名、列表、历史、搜索与 WebSocket 验证，隔离启动耗时 1.284 秒。该值是启动验证数据，不代表生产页面点击延迟。镜像内的 Pi 另通过完成、输出上限和缺失终止事件三种协议场景，确认完成事件不等待 HTTP EOF、用量保留且 reader 关闭。验证未调用真实模型。

完整镜像文件核对：WebUI 5538 个、Worker 28932 个、保留 Executor 500 个。线上再核对 WebUI 5538 个文件及每个 Worker 1525 个相关文件，全部一致。Terminal 包版本与文件核对通过。

五个服务均健康，持久卷、内存限制及原有活跃 Executor 身份核对通过。部署前记录为 0 个 active run、0 个未完成 job，四个 Worker 均无正在运行的会话。部署带旧构建回滚路径，生产 compose 已固定到新镜像。本次启动检查中 WebUI 的 256 行日志无 ERROR、traceback 或 WebSocket timeout；四个 Worker 的 Docker 日志没有输出，因此不从这份日志推断之后不会再发生错误。

## 尚未通过的全仓检查

全仓 workspace manifest gate 仍拒绝四个已有清单：`client/connection`、`client/ui-plugin-manager`、`client/ui-primitives`、`client/ui-trajectory`。四个文件均与本轮开始的 HEAD 完全相同；本次搜索包规则及其接受、拒绝场景检查通过。导出 JSDoc 的 123 项已有违规位于其他文件，本次新增项已修正。

本轮没有重跑全量 GUI，不能据此声明全部 GUI 通过。`VERSION_NOTES.md` 未修改；`subproject` 仅作为参考，未写入代码。源代码指纹、构建日志、部署记录与调查日志保存在构建目录 `~/.cache/wanglabai/builds/0.8.0-20261014-232935`；上游截断响应的发生原因仍需从上游日志追查。
