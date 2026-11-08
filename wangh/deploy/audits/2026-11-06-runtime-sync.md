# 2026-11-06 运行时上游同步与执行器资源审计

本轮把 wangh/open-terminal 与 wangh/terminals 逐文件三方合并到参考上游，复核并行用户的后台进程管理，按用户决定提高执行器资源上限，并为云端浏览器补齐执行器侧的出站限制。参考仓库 subproject/ 只读；没有修改 VERSION_NOTES.md，没有构建镜像、操作容器或部署，没有调用付费模型。

## 基线与锁定状态

| 来源 | 原锁定 | 新锁定 | 结果 |
| --- | --- | --- | --- |
| open-terminal | 3994f093 / 0.14.5 | 5c6c2f8aab97a84b7730a0e416fa03c048f9daa1 / 0.16.6 | `check` ok，`verify --offline` overlay replay ok，patch sha256=2e90ba21… |
| terminals | 9221b3b7 / 0.2.5 | 16a96e1f68eef4027613f394d845f1d28cb56f43 / 0.3.1 | `check` ok，`verify --offline` overlay replay ok，patch sha256=50f34174…（含下文统一空闲时钟对 base.py 的修改） |

步骤：

1. 在临时目录对每个文件做 `git merge-file`（base=原锁定提交，ours=当前 wangh 文件，theirs=新提交），冲突逐段手工解决，候选树先单独跑测试。
2. 写回前逐文件比对当前树与候选树，确认并行任务未提交的修改（env.py、log.py、test_terminal_lifecycle.py、proxy.py）都已包含在候选中，然后只覆盖、不删除。
3. 离线缓存 ~/.cache/wanglabai-upstreams/<name> 原本只有旧提交。用 `git --git-dir <cache> fetch <subproject 路径> <sha>` 把新提交放入缓存（只写缓存，不改 subproject）。
4. 修改 upstreams.json 中这两项的 commit/version，`dry-run --offline` 显示 base=新提交、无剩余上游差异，再运行 `record --source <name> --offline --yes`、`check`、`verify --offline`。

`check` 中 dsh 仍报告 `patch-source-mismatch`，来自 DSH 核心同步任务未提交的修改，与本轮无关。

## OpenTerminal 0.14.5 → 0.16.6

冲突集中在 main.py（7 段）、env.py、utils/fs.py、utils/log.py、README.md；其余文件干净合并，新增文件 browser/{__init__,chrome,rewrite,router}.py、browser/runtime.js、desktop.py、desktop_native.py、frames.py、utils/events.py、utils/git.py 原样引入。.github/workflows/docker.yml 与本地一样保持删除，README.md 按 prefer_local 保留本地版本。

已采用：

- LogReader（13afaba）：read_log 改为增量读取，按偏移续读，不再每次从头扫描整份 JSONL。它只改变读取方式；进程归属仍由 `_get_process` 按 x-user-id/x-session-id 过滤，所以没有跨用户可见性问题。本地 close() 对 `_flush_task` 的 cancel+gather 保留；收尾的 finally 合并为先写结束记录，再设置状态、`finished_at`、`notify_output()` 与 `on_finish`。
- 终端会话断线保留：WebSocket 断开后 shell 继续运行（1 MiB 历史、reader task），300 秒无人重连由 `_maintenance_loop` 回收；增加流控/ack、输入队列（64 条 / 1 MiB）、activity/chat 消息。
- `/events`、`/git/*`、`/execute` WebSocket（进程列表与输出流）、`port.watch_listening_ports`、`--isolated` 与 `OPEN_TERMINAL_ISOLATED`。
- fs.listdir 增加 `created` 字段与 GNU `stat --printf=%n\0%.9W\0` 批量回填，保留本地 scandir + realpath 过滤。

本地调整：

- `utils/events.py` 顶层 `from watchfiles import awatch` 改为在 send_changes 内延迟导入，并捕获 `(ImportError, OSError, RuntimeError)`。测试环境没有 watchfiles 时整个 main 无法导入（65 个测试报错），镜像里 watchfiles 由基础镜像的 `uvicorn[standard]` 提供。
- `_user_terminal` 保留"必须有已连接的查看者"条件。上游允许模型工具向已断开的 shell 输入；本地规则是断开的 shell 只保留以便重连，不接收工具输入。
- `/files/compare` 保留本地 Semaphore(2) 的有界实现，丢弃上游重复定义。
- 新增 `OPEN_TERMINAL_MAX_PROCESSES`（默认 0 = 上游行为不限），`/execute` 在运行中进程数（含正在创建的）达到上限时返回 429。执行器入口默认取 `AGENT_EXECUTOR_MAX_PROCESSES`；Agent 策略把两者都设为每用户 run 数 × 每会话 job 数（当前 16，见"三方分工"）。
- test_terminal_lifecycle.py 中 `test_second_terminal_connection_keeps_first_shell` 的桩从 `receive_text` 改为 `receive_json`（上游 `_authenticate_websocket` 改用 receive_json），并新增进程上限测试。

暴露面判断（浏览器路由与桌面）：

- WebUI 的 routers/terminals.py 只放行 ALLOWED_WORKSPACE_PATHS（files/*、workspace/*），新增的 `/git/*`、`/events`、`/execute` WS、`/browser/*`、`/desktop` 都无法从浏览器到达；DSH 通过网关 capability 访问执行器，也不经过这些路由。
- 上游 browser 路由按 owner 的 sha 分 profile（`$HOME/.local/state/open-terminal/browser/<sha>`），Chrome 用 `--remote-debugging-pipe`，不开 TCP 端口，单用户隔离本身成立。但 proxy 模式由 OpenTerminal 进程用 httpx 抓取页面，不经过 Chromium 的托管策略，会绕开下文的出站代理。因此执行器入口默认 `OPEN_TERMINAL_ENABLE_BROWSER=false`；以后要开启，必须先让该 httpx 客户端也走出站代理。
- 桌面需要 X/VNC 组件，执行器镜像没有安装，入口默认 `OPEN_TERMINAL_ENABLE_DESKTOP=false`。
- 执行器设置 `OPEN_TERMINAL_ISOLATED=true`：HOME 持久且完全访问模式可写，放在 HOME 的 config.toml 不能再改写执行器自身的服务配置（multi_user、CORS、日志目录等）。

## Terminals 0.2.5 → 0.3.1

只有 routers/proxy.py 的 import 一段冲突（保留本地并加入 verify_spec_access）；base.py（ProvisioningError、list_user_data/cleanup_user 默认 NotImplementedError）、config.py（network_profiles、docker_host_data_dir、provision_timeout_seconds）、auth.verify_spec_access、lifecycle 的 `/terminals/data` 与 `/terminals/cleanup`、policy 的 network_profile、kubernetes/operator/frontend、uv.lock、pyproject 0.3.1 干净合并；新增 utils/network_profiles.py。数据库模型无变化，不需要迁移。

生产实际运行的是 wangh/runtime 下的覆盖文件（Dockerfile 把 terminals_backend.py 复制为 backends/docker.py，terminals_proxy.py 复制为 routers/proxy.py），所以上游行为要单独移植：

| 上游变化 | 处理 |
| --- | --- |
| ProvisioningError → 503 | terminals_proxy.`_resolve_instance` 已移植；HTTP 代理两处重试路径先停心跳再重新抛出 HTTPException，不再被吞成 502 |
| openapi.json 用 verify_spec_access | 两个 openapi 路由已移植（允许管理 API key 在无用户上下文时取工具规格） |
| network_profile | `_network_name` 先解析策略的 network_profile，未知配置抛 ProvisioningError；reconcile 遇到无效策略时保留容器、记录错误 |
| 按 NetworkMode 判断主机 | `_extract_instance_info` 改为读容器实际 NetworkMode：命名网络用容器名:8000，default/bridge/host/none 用发布端口 |
| `/terminals/data` | Wanglab 后端不实现 list_user_data；lifecycle 路由捕获 NotImplementedError 返回 501，而不是 500 |
| 通用 WS 代理（任意路径） | 未移植到覆盖文件。它会把 /browser/view、/execute 等新 WS 暴露给 Terminals 调用方；需要浏览器视图时再加针对性的路由 |
| containers.run 自动拉取、docker_host_data_dir、cleanup_user | 未移植。执行器镜像本地构建，不应从仓库拉取；Agent 存储已有 purge/trash 接口 |

wangh/runtime/tests/test_file_comparison_proxy.py 里针对上游包 proxy 的两项用例随 0.3 的签名变化（`_ws_proxy(ws, path, …)` 与 `ws.query_params`）调整了桩；Wanglab 覆盖文件的断言不变。

## 并行用户后台进程管理

| 问题 | 影响 | 处理 |
| --- | --- | --- |
| 资源漂移阻塞用户 | reconcile 与 409 收养只容许镜像差异。改 cpu/memory/ShmSize 后重新部署，正在运行的执行器被判为"不能安全收养"，用户在手工删除容器前一直无法使用。未提交的 ShmSize 改动本身就会让所有旧执行器指纹不符 | `_agent_container_matches` 增加 `allow_resource_drift`：Memory、MemorySwap、NanoCpus、CpuShares、ShmSize、PidsLimit、CgroupParent 以及对应的容量类环境变量取容器现值重算指纹，用户、挂载、CapAdd/CapDrop、SecurityOpt、MaskedPaths、ReadonlyPaths、网络、其他环境变量仍严格比较。收养后记录警告，空闲回收后按新限制重建。ShmSize/PidsLimit 未设置时不进入指纹，旧容器指纹可以重现 |
| 无 PidsLimit | 一个用户的 fork 炸弹可以耗尽宿主 PID（cgroup v1 按线程计数） | 新增 `TERMINALS_AGENT_PIDS_LIMIT`，默认 4096，0 关闭，64 以下拒绝；写入 HostConfig 与指纹 |
| `/execute` 无上限 | 遗弃的后台命令可在执行器内无限累积 | `OPEN_TERMINAL_MAX_PROCESSES`，由 Agent 策略设为与网关相同的派生上限（16） |
| 跨用户可见性 | — | 每个用户独立容器与 PID namespace；同一容器内 OpenTerminal 与网关都按 user/session/run 过滤进程与终端。bwrap 命令另有私有 PID/proc。无需修改 |
| 僵尸进程 | — | 执行器以 tini 为 PID 1；bwrap 在其 PID namespace 内回收。无需修改 |
| 重启后的孤儿容器 | 执行器无 RestartPolicy，宿主重启后保持 stopped | 下次访问时 provision 遇到 409 会删除已停止的同名容器再创建；运行中的容器由 reconcile 收养（现在也容许资源漂移）。长期不再访问的用户会留下已停止容器（数据在 bind mount，删除安全），可由运维定期清理 |
| 断开的终端 | 0.16 起 WS 断开后 shell 保留 | 300 秒无人重连由 `_maintenance_loop` 关闭 |

未修改、交给模型代理（gateway.py 属其所有）：

- 网关 `_executor_processes` 与终端没有空闲回收。运行（run）异常结束且未发 DELETE 时，后台进程一直占用 `AGENT_EXECUTOR_MAX_PROCESSES` 名额，直到整个执行器被空闲回收。建议按 run 租约过期（约 120 秒）回收不再属于活动 run 的进程。
- 空闲计时与"运行中的后台进程"问题已在下文"统一空闲时钟"中解决：Terminals 不再只看经它代理的流量，执行器内有用户进程时不会因空闲被回收。

## 资源取值

用户决定：内存最多 128 GiB，32 核。

| 项目 | 原值 | 新值 | 位置 |
| --- | --- | --- | --- |
| 共享池 AGENT_SHARED_CPU_CORES | 16 | 32 | env.py 默认、compose、agent-runtime 默认 |
| 共享池 AGENT_SHARED_MEMORY_BYTES | compose 64 GiB / 代码默认 32 GiB | 128 GiB（137438953472） | 同上 |
| 每用户 AGENT_USER_CPU_CORES / TERMINALS_MAX_CPU | 6 / 6 | 16 / 16 | 同上 |
| 每用户 AGENT_USER_MEMORY_BYTES / TERMINALS_MAX_MEMORY | 12 GiB / 12Gi | 32 GiB / 32Gi | 同上 |
| TERMINALS_MAX_STORAGE | 2G | 4Gi | compose |
| TERMINALS_AGENT_PIDS_LIMIT | 无 | 4096 | compose、后端默认 |
| TERMINALS_AGENT_SHM_SIZE | 512Mi | 512Mi（不变） | compose |
| 宿主父 cgroup /wanglabai-harness | 无限制 | 32 核 / 128G / 65536 pids | setup-resource-pool.sh 默认值，需在宿主执行 |

理由：

- CPU 可压缩。每用户 16 核上限配合相同 CpuShares（1024），单个用户可以用掉半个池，两人以上同时满载时按份额平分，不会互相饿死。
- 内存不可压缩，超出父 cgroup 会触发 OOM。128/32 意味着 4 个用户同时达到上限才会耗尽共享池；取 48 GiB 时 3 个重度用户（LibreOffice 转换 + Chromium + 构建）即可耗尽。因此选 32 GiB，接近原 6/12 的比例放大。
- TERMINALS_MAX_STORAGE 原为 2G，而另一任务已把 AGENT_WORKSPACE_QUOTA_BYTES 提到 4 GiB。Terminals 的 `_clamp_policy` 会把策略存储钳到 2G，WebUI 的 `ensure_agent_terminal_policy` 随后报 "policy was clamped"。改为 4Gi 后两者一致。
- AGENT_SHARED_* 在生产只是上报的预算：宿主 /sys/fs/cgroup/{cpu,memory,pids}/wanglabai-harness 当前 `cpu.cfs_quota_us=-1`、`memory.limit_in_bytes` 为无限、`pids.max=max`（已有 3 个子 cgroup）。真正的上限需要运维以 root 运行 setup-resource-pool.sh。脚本本轮增加 pids 支持；use_hierarchy 已为 1 时不再写入（有子 cgroup 时写入会 EBUSY）；处理 memsw 与 memory 的写入顺序。cgroupfs 目录重启后不保留，需要在 docker.service 之前重新执行。
- agent-runtime（独立 Node 调度器，生产未启用）按预留计算并发：floor(32/16)=2。生产使用本地调度（AGENT_RUNTIME_LOCAL_CONCURRENCY=64，每用户 4 个 run），不受影响；以后启用 Node 调度器时需要显式设置 AGENT_RUNTIME_CONCURRENCY。

## DSH worker CPU 动态分配

现状：4 个 worker 各 `cpus: 4`（CFS 硬配额）、16 GiB、`--max-old-space-size=4096`。

| 方案 | 评价 |
| --- | --- |
| 保持 4 核硬配额 | 宿主 176 核基本空闲时 worker 也无法借用；GC 与 libuv 线程并发突发会在 100ms 周期内用完配额被节流，表现为长尾延迟 |
| 只用 cpu_shares | 无上限，单个 worker 失控时可占满宿主 |
| 提高上限 + 等份额（采用） | `cpus: 8`、`cpu_shares: 1024`：空闲时可突发到 8 核，竞争时按份额平分；4 个 worker 合计最多 32 核，与执行器池同量级 |
| 共享 cgroup_parent | 可以给 4 个 worker 一个合计上限，但同样需要宿主脚本维护，暂不采用 |

内存：保持 `mem_limit = memswap_limit = 16 GiB`，增加 `mem_reservation: 8 GiB`（软限制，宿主内存紧张时优先回收）。Node 堆从 4096 提到 12288（容器限制的 75%）。原配置下 V8 在 4 GiB 时就以 "heap out of memory" 退出，中断该 worker 上的全部会话，而容器还有 12 GiB 未用；剩余 4 GiB 留给 Buffer、原生模块与 SQLite。

## 三方分工（OpenWebUI / DSH / Terminals）

| 决策 | 归属 | 唯一来源 | 其他两方的角色 |
| --- | --- | --- | --- |
| 身份认证、用户隔离、模型与路由、计费/积分、聊天记录 | OpenWebUI | WebUI 数据库与配置 | DSH 与执行器只接收 WebUI 签发的 key/capability |
| 工作区根路径与会话目录绑定 | OpenWebUI | `agent_workspace.AGENT_WORKSPACE_ROOT`，经 Agent 策略的 `AGENT_WORKSPACE` 下发 | Terminals 只校验它等于执行器挂载点（`_AGENT_WORKSPACE_MOUNT`），不一致即 ProvisioningError；不再自行覆盖 |
| 并发上限 | OpenWebUI | `AGENT_MAX_CONCURRENT_RUNS_PER_USER`（每用户 run，claim 时判定）与 `AGENT_MAX_CONCURRENT_JOBS_PER_USER`（DSH 每个 Agent 会话的后台 job） | 执行器的 `AGENT_EXECUTOR_MAX_TERMINALS` / `AGENT_EXECUTOR_MAX_PROCESSES` / `OPEN_TERMINAL_MAX_PROCESSES` 由 WebUI 设为二者乘积（`AGENT_EXECUTOR_MAX_ACTIVE_PER_USER`，当前 4×4=16），只做兜底 |
| 生命周期策略（空闲时长） | OpenWebUI | DSH 会话：`AGENT_IDLE_TIMEOUT_MINUTES`（compose：`WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES`，默认 15）；执行器：`AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES`（compose：`WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES`，默认 30），env.py 强制执行器 ≥ DSH | DSH worker 从同名环境变量读取（wanglab.patch.yml 的 `liveAgentIdleTimeoutMinutes`）；Terminals 从 WebUI 下发的 Agent 策略 `idle_timeout_minutes` 读取 |
| 开通与重连 | OpenWebUI | `agent_terminal.ensure_agent_runtime()`：对齐策略、解析路由（执行器被回收时重新开通）、推进空闲时钟 | agent_runtime.py、harness_runtime.py（3 处）、dsh_web.py 不再各自组合 `ensure_agent_terminal_policy` + `resolve_agent_runtime_route` |
| 会话、Agent run、上下文与压缩、事件流 | DSH worker | DSH session store | WebUI 只按 session 转发与记录 |
| 每用户进程、文件系统、后台作业、浏览器 | Terminals / 执行器 | 每用户容器 | WebUI 通过网关 capability 使用；DSH 通过执行器网关调用 |

本轮去掉的重复决策：

- 两处各自决定的空闲时长：原先 DSH 10 分钟写在 worker 的 compose（`WANGLAB_DSH_AGENT_IDLE_TIMEOUT_MINUTES`），Terminals 30 分钟写在 Terminals 自己的配置（`TERMINALS_IDLE_TIMEOUT_MINUTES`），二者没有约束关系。现在两个值都由 OpenWebUI 的 env.py 决定：`AGENT_IDLE_TIMEOUT_MINUTES` 传给 DSH worker，`AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES` 经 Agent 策略传给 Terminals，并保证执行器 ≥ DSH、两者都是 5 的倍数。`WANGLAB_DSH_AGENT_IDLE_TIMEOUT_MINUTES` 与 `TERMINALS_IDLE_TIMEOUT_MINUTES` 保留为覆盖项（后者也被 env.py 读取为执行器值），compose 中已不再单独设置。unified-entrypoint.sh 让 Terminals 的服务级默认值取 `AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES`。
- 两套互相矛盾的并发闸门：此前执行器以每用户 4 个终端/8 个进程拦截，而 DSH 的 4 是每个 Agent 会话的 job 数、WebUI 允许每用户 4 个 run。两个会话各开 3 个后台 job 时，执行器会拒绝 DSH 已经接受的第 5 个。现在执行器上限由 WebUI 按乘积下发。compose 中 worker 与 webui 的两个并发值改为同一插值变量。
- 两处解析工作区根：Terminals 后端原先把 `AGENT_WORKSPACE` 硬编码覆盖为 /home/user/workspace，WebUI 的值不起作用；现在后端只校验。
- 一处重连路径漏掉策略对齐：harness_runtime 的取消路径只解析路由不对齐策略；现在所有调用都经过 `ensure_agent_runtime`。

仍保留、但不是重复决策的：agent-runtime（Node 调度器，生产未启用）按资源预留计算自己的并发；dsh_web 的终端标签上限 `min(4, JOBS)` 是 UI 限制。

## 统一空闲时钟

规则：DSH 会话与用户执行器使用同一套活动事件计时（一个时钟），各自的空闲时长都由 OpenWebUI 决定，执行器时长不短于 DSH 会话时长；用户回合、Agent run、工具调用和运行中的后台进程都算活动；有活动 run 或运行中后台作业的执行器永远不会因空闲被回收；执行器不会因空闲先于其 DSH 会话被回收。

实现：

| 活动来源 | 推进方式 |
| --- | --- |
| 用户回合、DSH 会话请求（打开、附着、RPC） | dsh_web `_resolve_target` 每次解析 DSH 目标时后台调用 `touch_agent_runtime_activity`（每用户 30 秒节流，不阻塞请求，不开通） |
| Agent run 运行中 | local_agent_dispatch 每次租约心跳（≤20 秒）上报；run 结束时强制上报一次（不受节流） |
| 工具调用、终端、工作区与文件请求 | 都经过 `ensure_agent_runtime`（路由解析即活动）或 Terminals 代理（原有的活动记录） |
| 执行器内的后台进程（含网关直接启动、绕过 OpenTerminal 的进程） | Terminals 回收前用 Docker `top` 检查容器进程；除入口脚本、tini、OpenTerminal、网关、出站代理以外的任何进程（bwrap、作业、shell、Chromium、开发服务器）都视为活动，重置空闲时钟。Docker 查询失败时保守保留，容器已不存在时允许清理 |

新的 Terminals 端点 `POST /api/v1/agent-runtime/activity`（管理 key）只推进已跟踪执行器的时钟并返回 `tracked`；返回 false 时 WebUI 丢弃缓存路由，下一次 `ensure_agent_runtime` 重新开通。

与 DSH 的对齐：DSH 的 `SessionAgentLifecycle` 在 Agent 空闲、收件箱为空、无租约、无 running/stopping job 且距最后事件超过空闲时长时退休（30 秒扫描）。执行器侧使用不短于它的执行器时长（默认 30 对 15 分钟），另加 `TERMINALS_AGENT_IDLE_GRACE_SECONDS`（默认 60 秒）覆盖 WebUI 的 30 秒上报节流，Terminals 每 60 秒扫描一次。因此执行器的空闲回收总在 DSH 会话退休之后；即使两个值被设为相等，宽限也保证执行器不会先于 DSH 会话回收；DSH 有运行中的 job 时两边都不回收。执行器是每用户共享的，它跟随该用户最后一个活跃会话。

已知边界：DSH worker 崩溃后遗留在网关里的进程没有 DSH 会话可对应，执行器会因"有用户进程"一直保留，直到进程结束或运维处理（与网关缺少空闲进程回收是同一问题，见上文交给模型代理的事项）。

### 空闲时长取值

用户要求按使用数据估计、取 5 的倍数。聚合查询在 wangh/deploy/ops/idle-gap-histogram.sql：只读事务，只输出分桶计数与百分位，不含用户、对话 id 或内容。度量为同一对话内上一次顶层 run 结束（`finished_at`）到下一次顶层 run 创建（`created_at`）的间隔，排除子 Agent/工作流 run；第 3 个查询给出跨对话的每用户间隔（执行器按用户共享）。"同一次坐下"指间隔小于 2 小时。

用户在生产运行的结果（最近 30 天）：

| 指标 | 值 |
| --- | --- |
| 全部间隔 / 同一次坐下的间隔 | 3839 / 3324 |
| 同一对话 P50 / P75 / P90 / P95 | 3.5 / 11.5 / 31.9 / 52.3 分钟 |
| 10 / 15 / 20 / 30 分钟内继续的比例 | 72.4% / 80.1% / 84.5% / 89.4% |
| 每用户（跨对话）P90 | 35.7 分钟 |

决定（用户确认）：DSH 会话 15 分钟，执行器 30 分钟。

- 两者的范围不同。DSH live Agent 属于一个对话，对应同一对话内的间隔；执行器由该用户所有对话共享，对应每用户（跨对话）的间隔，且必须比单个对话的 DSH 会话活得更久。
- DSH 15 分钟覆盖 80.1% 的同一对话继续。超过 15 分钟的继续只是从持久历史冷启动 Agent，代价小，所以不按 P90 取更长的值占用 worker 内存。
- 执行器 30 分钟覆盖 89.4% 的同一对话继续，接近同一对话 P90（31.9）；每用户 P90 为 35.7，30 分钟略低于它。执行器回收会丢失 shell 状态并需要重新开通，但运行中的后台作业不会被回收，所以 30 分钟加 60 秒宽限足够。
- 曾按"两个 P90 中较大者向上取整"的规则把共用值定为 40，用户改回分开的 15 / 30。

强制关系：`agent_terminal_idle_timeout_minutes()` 把执行器值取为 max(执行器, DSH)，任一方为 0（关闭空闲回收）时执行器为 0；两个值都向上取到 5 的倍数，上限 1440。

改动位置：env.py 的 `agent_idle_timeout_minutes`（默认 15）与新的 `agent_terminal_idle_timeout_minutes`（默认 30）；agent_terminal.py 的 Agent 策略 `idle_timeout_minutes` 改用 `AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES`；compose.json 中 5 处 `${WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES:-15}`（4 个 worker 与 webui），webui 另有 `AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES=${WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES:-30}`；wanglab.patch.yml 的 DSH 预设回退值 15；unified-entrypoint.sh 两个 Terminals 启动块的默认值 30。

更新方法：运行 `psql "$WANGLAB_DATABASE_URL" -X -f wangh/deploy/ops/idle-gap-histogram.sql`。第 2 个查询（同一对话）用于 DSH 会话时长，第 3 个查询（每用户）用于执行器时长；按选定的覆盖比例取值，向上取到 5 的倍数，分别写入生产 .env 的 `WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES` 与 `WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES` 后 `docker compose up -d`（webui 与 4 个 worker 一起重建）。代码与 DSH 预设都会把非 5 倍数向上取整，0 表示关闭空闲回收。

## UVICORN_WORKERS

保持 1。Terminals 作为同一容器内的独立进程运行（sqlite），不受 uvicorn worker 数影响；但 LocalAgentDispatcher 的队列、pending/running 集合、Semaphore(64)、取消监视，以及执行器路由缓存、策略缓存都是进程内状态。多个 worker 会各自启动调度器，按进程拆分并发上限，取消请求可能落在没有该 run 的进程上。记忆中"生产 8 个 Uvicorn worker"早于嵌入式布局，已不适用。

## 云端浏览器执行器支持

wangh/deploy/audits/2026-11-06-plugin-integration.md 在本轮结束时仍不存在，没有收到插件任务的运行时请求。需求按 subproject/plugin/dsh-browser（0.5.7）与 OpenTerminal 浏览器路由自行整理：

- dsh-browser 的系统浏览器载体按 PATH 与 `/usr/bin/chromium` 查找（可用 `DSH_BROWSER_CHROME_PATH` 覆盖），以 `--remote-debugging-port=0`（只监听 127.0.0.1）启动，无显示时 `--headless=new --disable-gpu --disable-dev-shm-usage`。
- 它在容器内（`/.dockerenv` 或 `container` 变量）会自动加 `--no-sandbox` 并在 stderr 说明。执行器以非 root 运行，CapDrop ALL + no-new-privileges，Chromium 的 namespace 沙箱依赖非特权 user namespace，与 bwrap 相同，应能启动。是否真的需要 `--no-sandbox` 需在部署后实测；如果不需要，插件应提供关闭自动降级的开关（插件代码不属本任务）。
- 浏览器必须运行在用户自己的执行器里，不能在共享的 DSH worker 里启动，否则所有用户共用一个浏览器进程与网络身份。

已实现（执行器侧）：

| 需求 | 实现 |
| --- | --- |
| 软件包 | 已有 chromium、fonts-noto-cjk、agent-browser 0.33.2（`AGENT_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium`）；新增 fonts-noto-color-emoji。构建时校验 `import PIL, watchfiles, websockets` |
| /dev/shm | 已有 ShmSize 512Mi；headless 模式另带 `--disable-dev-shm-usage`，计入每用户 32 GiB 内存上限 |
| 浏览器出站限制 | 新增 wangh/runtime/browser_egress_proxy.py：只监听 127.0.0.1:18080 的 HTTP/CONNECT 代理，自己解析目标，任一解析结果非公网（Docker 网段、宿主 10.201.x、169.254 元数据、回环、CGNAT、组播、保留段、IPv6 ULA/链路本地、IPv4 映射地址）即拒绝，然后连接已校验的地址，防止 DNS rebinding；只放行 80/443；最多 256 条隧道；去掉 Proxy-* 头，每个上游连接只转发一个请求。`WANGLAB_BROWSER_PROXY_ALLOW_CIDRS` / `DENY_CIDRS` / `PORTS` 可调 |
| 强制走代理 | wangh/runtime/chromium-policy.json 安装到 /etc/chromium/policies/managed 与 /etc/opt/chrome/policies/managed：`ProxySettings fixed_servers http://127.0.0.1:18080`（托管策略优先于命令行 `--proxy-server`），`WebRtcIPHandling=disable_non_proxied_udp`，关闭登录、同步、密码管理与指标上报 |
| 代理进程 | executor-entrypoint.sh 在独立的重启循环中运行代理，不加入 `wait -n`：代理崩溃时浏览器请求失败关闭，但不会拖垮用户的 shell 与运行中的进程。`WANGLAB_BROWSER_EGRESS_PROXY=false` 可关闭（此时浏览器无法联网） |
| 数据服务隔离 | compose 新增 `wanglabai-data`（internal: true）网络，redis 与 postgres 只在该网络，webui 同时加入两个网络。执行器、worker 留在 `wanglabai`，NetworkMode 不变，执行器无需重建。此前 redis 无密码且可被用户 shell 直接访问 |
| 每用户限制 | 浏览器运行在用户执行器内，受 16 核 / 32 GiB / 4096 pids / 统一空闲时钟约束；profile 在用户 HOME 或 /tmp |

残留风险：

- 用户 shell 的 curl 等不经过代理，仍可访问 `wanglabai` 网络上的 webui:8080、dsh-worker-*:8000 与其他执行器的 8000 端口。这些端口都要求 API key 或 HMAC capability，但不是网络层隔离。需要网络层隔离时，可在宿主 DOCKER-USER 链拒绝执行器之间、执行器到 worker 的流量（运维操作，本轮未做）。
- Chromium 默认对 localhost 直连，所以页面可以访问本执行器内的 OpenTerminal（127.0.0.1:8001）与网关（8000）。两者都要求 key，且只属于同一用户。
- 若实验室需要浏览内网站点，应设置 `WANGLAB_BROWSER_PROXY_ALLOW_CIDRS`，并注意宿主 10.201.2.89 位于同一网段。

## wanglab-executor-fs 与 DSH 上游 fs 修复

DSH 核心同步任务提出三项上游修复（均不在当前锁定的 5badb150 中）：

| 上游提交 | 是否适用 | 处理 |
| --- | --- | --- |
| 32004176bf、ae0dfd1003：只在请求路径开头展开 `~` | 适用。执行器文件系统把路径原样发给网关，`~/notes.md` 会被解析成工作区下名为 `~` 的目录 | wanglab-executor-workspace.mjs 新增 `executorHomePath()`：路径为 `~` 或以 `~/` 开头时替换为执行器 HOME `/home/user`（Terminals 为每个执行器设置的值，不使用 DSH worker 自己的 HOME）；`~user`、中间的 `~` 段、POSIX 上的 `~\`、cwd 与目录项名称保持字面。wanglab-executor-fs.mjs 的 `resolve` 与 `lstat` 在发送前调用它。展开后的绝对路径照常经过路由发现与网关沙箱检查，workspace-write 下 `~/workspace/...` 可用，`~/.ssh` 等仍被拒绝 |
| 27a4010098：移动时保留源文件删除失败的原始错误 | 不适用于本文件。锁定版本的 `FileSystem` 没有 `moveFile`，wanglab-executor-fs 也没有移动操作；客户端已原样保留网关返回的 `detail.code`，只把非预期的异常继续抛出 | 相近的问题在网关（gateway.py，属模型代理）：`_executor_atomic_write` 中 `os.replace` / `os.link` 的非配额 OSError（EACCES、EROFS、EISDIR、ENOTDIR、ENOENT）直接抛出，FastAPI 返回无 JSON 的 500，客户端只能报 `FS_IO_ERROR`。建议网关按 errno 映射为 FS_PERMISSION_DENIED / FS_NOT_REGULAR_FILE / FS_NOT_DIRECTORY / FS_NOT_FOUND，其他异常继续抛出 |
| b1c8c9bbbc、f9ef03834a：glob 用 rg 参数剪枝 | 静态核对通过 | 执行器镜像的 rg 由 Dockerfile 从 DSH 依赖中的 `@vscode/ripgrep-linux-x64@1.18.0` 复制到 /usr/local/bin/rg。本仓库锁文件与上游 f9ef03834a 的锁文件对该包的 integrity 相同（sha512-mQ3bVrUp…），即上游测试使用的同一二进制。宿主上一份同 integrity 的副本（旧构建产物）中的版本串为 `ripgrep 15.0.0 (rev 3a612f88b8)`；用该副本在临时目录按上游 argv（`--files --glob=!** --glob={src,lib}/ --glob=src/lib/*.ts ...`）运行，结果与不剪枝时一致。未运行容器 |

## 验证

| 套件 | 结果 |
| --- | --- |
| wangh/open-terminal/tests | 100 passed |
| wangh/terminals/tests | 40 passed |
| wangh/runtime/tests（pytest，含新增 test_executor_resource_drift 16 项、test_browser_egress_proxy 22 项、test_executor_idle_lifecycle 13 项） | 226 passed, 1 skipped, 1 failed |
| wangh/runtime/tests/*.test.mjs（node --test） | 在仓库内导入失败（本机没有安装 `@deepseek-ai/cordis`）。复制到临时目录并链接旧构建产物的 node_modules 后：binding 3、fs-stream 9、scopes 2、subprocess 4、workspace 4 全部通过（含新增的 `~` 测试）；attachments、executor-attachments、context 3 个文件因旧产物缺少 dsh-attachment-local / dsh-agent-loop 无法导入 |
| backend test_agent_workspace / test_terminal_proxy / test_agent_executor_route | 22 / 16 / 43 passed |
| backend test_agent_terminal、test_agent_runtime_status、test_agent_route_discovery | 8 / 2 / 6 passed |
| backend test_agent_idle_lifecycle（新增）、test_local_agent_dispatch | 23 / 8 passed |
| backend 更大范围（test_dsh_* / test_harness_* / test_agent_* / test_local_agent_*） | 1254 passed, 8 failed：test_dsh_carrier_recovery 3 项（`_connect_proxy_websocket` 对 SimpleNamespace 调用 websocket.receive）、test_dsh_prompt_admission 1 项与 test_harness_reasoning_contract 4 项（harness_runtime 的 subagentModels 改动），均来自并行任务未提交的代码，回溯不经过本轮函数 |
| agent-runtime test/resources.test.js | 5 passed；`node --check src/index.js` 通过 |
| `docker compose -f wangh/deploy/production/compose.json config -q` | 通过 |

失败项 test_websocket_protocols.py::test_legacy_backpressure_send_and_peer_close_share_drain 与环境有关：本机 .venv 是 websockets 16.1.1，测试注释说明 ≥16 删除了 drain 锁会触发该断言；生产在 Dockerfile.runtime 固定 websockets 15.0.1。尝试把 15.0.1 安装到临时目录被权限策略拒绝。

## 修改的文件

- wangh/open-terminal/**：合并结果（见上），另有 env.py `MAX_PROCESSES`、main.py `/execute` 上限、utils/events.py 延迟导入、tests/test_terminal_lifecycle.py
- wangh/terminals/**：合并结果，terminals/routers/lifecycle.py 的 501 处理
- wangh/deploy/upstreams.json（terminals、open-terminal 两项）、wangh/deploy/patches/{terminals,open-terminal}.{patch,json}（由 record 生成）
- wangh/runtime/terminals_backend.py、terminals_proxy.py、executor-entrypoint.sh、setup-resource-pool.sh
- 新增 wangh/runtime/browser_egress_proxy.py、chromium-policy.json、tests/test_executor_resource_drift.py、tests/test_browser_egress_proxy.py；修改 tests/test_file_comparison_proxy.py
- Dockerfile（executor 阶段）、wangh/deploy/production/Dockerfile.runtime、wangh/deploy/production/compose.json
- backend/open_webui/env.py（AGENT_USER_* / AGENT_SHARED_* 默认值；`agent_idle_timeout_minutes`、`agent_terminal_idle_timeout_minutes`、`AGENT_IDLE_TIMEOUT_MINUTES`、`AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES`、`AGENT_EXECUTOR_MAX_ACTIVE_PER_USER`）、agent-runtime/src/index.js（同名默认值）
- 统一空闲时钟与单一开通路径：backend/open_webui/utils/agent_terminal.py（`touch_agent_runtime_activity`、`ensure_agent_runtime`、派生执行器上限）、routers/agent_runtime.py、routers/dsh_web.py、utils/harness_runtime.py、utils/local_agent_dispatch.py；wangh/terminals/terminals/backends/base.py（宽限与忙碌检查钩子）；wangh/runtime/terminals_backend.py（Docker top 忙碌检查、宽限、工作区根校验）、terminals_proxy.py（activity 端点）、unified-entrypoint.sh、wanglab.patch.yml（DSH `liveAgentIdleTimeoutMinutes`）
- wangh/runtime/wanglab-executor-workspace.mjs（`executorHomePath`）、wanglab-executor-fs.mjs（resolve/lstat 展开开头的 `~`）、tests/wanglab-executor-workspace.test.mjs、tests/wanglab-executor-binding.test.mjs
- 新增 wangh/deploy/ops/idle-gap-histogram.sql、backend/open_webui/test/unit/test_agent_idle_lifecycle.py、wangh/runtime/tests/test_executor_idle_lifecycle.py；修改 test_agent_terminal.py、test_agent_route_discovery.py、test_agent_executor_route.py、wangh/runtime/tests/test_terminal_isolation.py、test_executor_resource_drift.py

未修改：gateway.py、ensure-provider-config.py、镜像标签。wanglab.patch.yml 只改了 session-controller 预设中的空闲时长表达式，没有新增 DSH 插件条目。

已知未覆盖：agent-runtime（Node 调度器，生产未启用）的心跳路径不上报活动；以后启用时需要同样调用 Terminals 的 activity 端点。

## 部署操作（由用户执行）

1. 构建 webui、executor 与 DSH worker 镜像（标签按发布惯例，本轮未改）。worker 镜像必须重建，wanglab.patch.yml 中的空闲时长预设才会生效；否则旧 worker 读不到已从 compose 删除的 `WANGLAB_DSH_AGENT_IDLE_TIMEOUT_MINUTES`，按旧默认 10 分钟退休（执行器仍在其后回收，方向正确，但不是 WebUI 决定的 15 分钟）。
2. 宿主以 root 执行 `wangh/runtime/setup-resource-pool.sh wanglabai-harness 32 128G 65536`，并用 systemd oneshot（Before=docker.service）在每次开机重复执行。执行后核对 `/sys/fs/cgroup/cpu/wanglabai-harness/cpu.cfs_quota_us=3200000`、`/sys/fs/cgroup/memory/wanglabai-harness/memory.limit_in_bytes=137438953472`、`/sys/fs/cgroup/pids/wanglabai-harness/pids.max=65536`。不执行这一步，32 核 / 128 GiB 只是上报值。
3. `docker compose up -d`：会创建 `wanglabai-data` 网络并重建 redis、postgres（网络成员变化）、webui 与 4 个 worker。数据卷不变；redis 与 postgres 重建期间有短暂中断。
4. 正在运行的执行器不需要手工删除：新 webui 启动 reconcile 时按资源漂移收养，空闲（执行器默认 30 分钟 + 60 秒宽限，且执行器内无用户进程）后按 16 核 / 32 GiB / 4096 pids 重建。旧执行器镜像没有出站代理与托管策略，重建前浏览器仍不受代理约束。
5. 无数据库迁移。新环境变量都有默认值，无需新密钥：`WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES`（→ `AGENT_IDLE_TIMEOUT_MINUTES`，DSH 会话，默认 15）、`WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES`（→ webui 的 `AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES`，执行器，默认 30）、`TERMINALS_AGENT_IDLE_GRACE_SECONDS`（默认 60）、`WANGLAB_AGENT_MAX_CONCURRENT_RUNS_PER_USER` / `WANGLAB_AGENT_MAX_CONCURRENT_JOBS_PER_USER`（默认 4 / 4）、`TERMINALS_AGENT_PIDS_LIMIT`、`OPEN_TERMINAL_MAX_PROCESSES`、`OPEN_TERMINAL_ENABLE_BROWSER`、`OPEN_TERMINAL_ENABLE_DESKTOP`、`WANGLAB_BROWSER_EGRESS_PROXY`、`WANGLAB_BROWSER_PROXY_*`。
6. 部署后在任一执行器内确认：`curl -x http://127.0.0.1:18080 -sI https://example.com` 成功；`curl -x http://127.0.0.1:18080 -sI http://webui:8080` 返回 403；`getent hosts redis` 无结果；agent-browser 打开公网页面正常，并检查 Chromium 是否仍带 `--no-sandbox` 启动。
7. 部署后运行 idle-gap-histogram.sql，按"空闲时长取值"一节决定是否调整 `WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES` / `WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES`。确认 `/api/v1/agent-runtime/activity` 在 Terminals 日志中有调用；在执行器内启动 `sleep 3600` 后让对话空闲 35 分钟以上，执行器应保留；不启动进程时，执行器应在约 31–32 分钟后回收，DSH Agent 在约 15 分钟后退休。
