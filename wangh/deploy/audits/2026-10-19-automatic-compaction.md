# 2026-10-19 自动上下文压缩故障：本地修复与隔离验证

用户要求“先不要更新，用户正在使用，你构造测试先”。本次只读取线上诊断数据、修改本地源码并运行隔离测试；没有部署、重启、推送、操作生产会话或触发付费模型请求。生产仍为 `0.8.0-20261019-010200`，源码基线为 `f3967059bd8a45f8eb2714a274f514e598133faa`。没有调用 Astra，也没有新增子代理。本地修复尚未提交。

## 诊断证据

目标会话的手动压缩失败原因为 `summarization truncated at the token cap (incomplete checkpoint)`。近期普通请求也出现 `max-tokens`，只有一个输出 token，没有实际答案。上游用量记录包含摘要请求 input 233,415 / output 1，以及普通请求 input 227,605 / output 1。没有发现能解释该现象的 OOM 或重启证据。

原生检查点没有错位：旧检查点覆盖的历史在切换到不兼容模型时会恢复为源消息。当前表层包含 81 次图片引用，恢复原生检查点的源消息后为 101 次。文本、推理和工具参数的保守估算约为 139,008 tokens；已安装 Pi 的图片估算另计 101 × 1,200，合计已超过 256,000 窗口，尚未包含完整请求的所有开销。此处引用的是 Pi 已有估算规则，不是新添加的图片计价算法。

## 本地修复

1. 自动压缩在新一轮开始时仍解析上一轮的临时 provider，而后端已经清理该 provider，产生 `NO_ADAPTER` 并跳过主动压缩。压力策略现在从当前模型选择解析容量；历史用量仍以原始请求 envelope 为锚点。上下文超限恢复继续使用实际失败的路由。切换路由也不再继承旧模型的输出预留。
2. token-meter 只要展开过原生检查点，就拒绝使用提供方实际用量。现在将当前表层和用量锚点按同一目标展开，在 envelope 相同且实际用量不低于估算下限时复用实际用量，并对后续消息计算带符号增量。
3. 公共 LLM 服务只复制 `contextWindow`，丢失适配器返回的 `compactionThresholdTokens`。现在保留并验证阈值，`resolveModelInfo()` 与 `prepareCall()` 都能取得独立复制的完整上下文配置。此前的 220,000 阈值会退回比例默认值 204,800；这不是“不触发”的唯一原因，但会导致错误的重复压缩决策。
4. 已安装 Pi 的输出限制函数在估算耗尽时保留最少一个输出 token，导致摘要与普通请求实际发送单 token 上限。适配器现在在发送前复用 Pi 的 `normalizeContext()` 和 `clampMaxTokensToContext()`，计入系统提示词、工具和实际图片出现次数。普通请求耗尽时交给现有上下文超限恢复；文本摘要需要其声明的输出预算，图片导致预算不足时交给现有 `IMAGE_OFFLOAD_REQUIRED` 持久省略和重试机制。无法恢复时保留原历史并失败，不接受不完整摘要。

没有改 agent loop、图片尺寸和编码策略、用户图片压缩设置、模型窗口、管理员阈值或持久格式。检查发生在现有适配器派发过程中，不新增页面或对话加载网络请求。新增输出预算检查会额外执行一次 Pi 估算；图片摘要恢复时还会试算需要省略的图片数量。本轮没有进行页面延迟基准测试。

## 测试与结果

隔离证据目录：`/home/wanglab/.cache/wanglabai/compaction-20261019-tests/`。

- `final-related.json` / `final-related.log`：相关 LLM、Pi 适配器、压缩、图片省略、token-meter 共 1,119 项，1,095 项通过、24 项失败。修改前对照的 `baseline-pi.json` / `baseline-pi.log` 在对应四个适配器文件中运行 71 项，已有相同 24 项失败；按测试完整名称比较，新增失败为零。存量失败为 `google-thinking.spec.ts` 4 项和 `whitespace-tool-results.spec.ts` 20 项，未当作通过或关闭。
- 两组协议测试的原模拟窗口只有 1,000，小于 Pi 的 4,096 安全预留，之前也会被静默限制为单 token。将这两组协议夹具改为 8,192 后，预算检查、最终工具参数与 Responses 结束处理专项 33 项通过。随后增加系统提示词预算用例，已包含在上述 1,119 项结果中。
- 已提交到工作树的新增用例覆盖当前路由替换、恢复原生历史后的用量锚点、阈值保留及非法阈值、真实 HTTP 派发前的图片预算恢复和纯文本耗尽。图片省略专项补充了摘要后通过真实 agent loop 继续回答、后续请求使用检查点、源事件保留的断言；该文件 15 项通过。
- `combined.spec.ts` / `combined.config.mts` / `combined.json`：独立缓存目录中的真实 Loader 组合测试，使用实际 AgentLoop、LLM、token-meter、BasicCompaction、ImageOffload、Pi 适配器和本地 HTTP 模型替身。合成历史含被删除的旧 provider、不兼容原生检查点、101 次图片引用和 233,416 tokens 的用量锚点。自动及手动两条路径均通过，均先持久记录图片省略，再生成一个完整检查点并继续回答；实际 HTTP 请求两次、输出上限均为 16,384；原始历史事件保留。没有使用生产对话数据。首轮测试脚本导入路径错误未执行用例，原错误报告保存在 `combined.json.import-failure` / `combined.log.import-failure`；修正脚本后两项通过。
- `snapshots.log`：现有 `compaction-output-reserve`、`compaction-summary-headroom`、`compaction-recovery` 三项 keyless 持久会话回放通过，其余 180 项按筛选跳过。没有重写已提交的持久会话样本；本次新增 101 图片组合用例仍是缓存目录中的独立测试，尚未纳入仓库自动回放清单。
- 四个变更包的 `tsc --noEmit` 通过，日志分别为 `pi-typecheck.log`、`meter-typecheck.log`、`llm-typecheck.log` 和 `compaction-typecheck.log`。修改的 14 个 TypeScript 文件 lint 通过，见 `lint-final.log`。四组双语 README 配对及文档预算检查通过。
- 全仓 `verify-export-jsdoc` 仍失败，报告 122 项既有缺失，见 `jsdoc.log`。新增预算检查导出没有该检查的违规；没有把全仓文档检查描述为通过。未运行完整 `doc-sync`、完整 GUI、全仓测试或真实上游压缩验收。

## 边界与发布状态

图片省略沿用现有规则，只能选择当前表层中的 user/tool 图片。仅隐藏在旧原生检查点源历史内的图片，不能直接作为当前省略事件的目标；若当前可选图片不足以释放摘要预算，操作仍会保留历史并报告失败。本次合成验证包含这类旧图片和足够的当前图片，证明目标故障组合可以恢复，不代表所有超大纯文本或不可分历史都可压缩。

以上为用户要求先隔离测试时的状态。随后用户明确授权“检查现在的使用情况，无使用的时候更新”。当前开始准备候选，仍须严格等待无人使用后才可切换；没有修改 `subproject/`、`version.ms` 或 `VERSION_NOTES.md`。

## 候选构建与空闲更新授权

候选为 `0.8.0-20261019-223600`，证据目录为 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261019-223600/`。冻结 18,838 个产品输入，在独立目录编译，工作树 13,630 个生成文件保持原样。四个 Host 包重新执行 TypeScript 编译与打包；LLM 公共契约没有变化，保留既有 Typert 契约产物。WebUI 使用新构建标识真实重新编译，同时保留旧页面所需的全部 immutable 资源。

新 Worker 继承当前生产镜像，仅替换 `llm`、`llm-pi-ai`、`token-meter`、`compaction-basic` 四个 `lib/index.js`。实际镜像内 28,935 个 Worker 文件和 6,774 个 WebUI 文件与完整打包清单逐一匹配；其余 DSH 插件、浏览器产物、静态 Shell、后端、Terminals 和 Executor 保留当前实现。镜像启动配置与环境保持一致，仅 WebUI 构建标识更新。首次私有构建遇到客户端依赖路径和不必要的全仓 Typert 扫描问题，调整私有构建配置后通过，原构建失败日志保存在候选目录，不修改产品代码规避构建。

`packaged-compaction.log` 为实际候选 Worker 内的隔离集成验证：真实打包 Loader、AgentLoop、LLM、压缩和 Pi 适配器处理不兼容原生检查点、101 次图片引用及已删除旧 provider 的组合。自动、手动两条路径均通过，均只向本地模型替身发送两次请求，输出上限均为 16,384，完整摘要后继续回答且源事件保留。测试仅挂载独立测试脚本，不挂载产品源码、运行包或生产数据。首次将测试辅助脚本放在运行时根目录时无法解析 Pi 的私有依赖；移至 Pi 包内执行后通过，没有向候选镜像添加任何依赖。

实际 Worker 启动冒烟通过：启动、健康检查、鉴权、HTML、新建会话、重命名、历史、搜索及 WebSocket。全 GUI、真实上游模型请求及已有 24 项适配器存量失败不在这些通过结果中；没有将它们描述为通过。

当前线上仍是 `0.8.0-20261019-010200`。多次活动检查存在 8～9 位最近三分钟活跃用户，即使数据库运行任务为零、四个原生 Worker 均无运行会话，也不判定无人使用。候选准备完成后由既有 `update-when-idle.py` 严格门控：每 30 秒观测，连续三次全部空闲，并在切换前再次复查；任何活动、缺失数据或查询错误均继续等待。附加守卫检查期间若源码或其他线上版本变化则阻止切换。上线结果以候选目录 `idle-update-status.json` 和 `production-verification.json` 为准。

候选 WebUI 在无外网、无生产挂载的独立 SQLite 容器内启动成功，`/api/version` 的版本、构建标识与候选一致，启动约 9.5 秒。候选已标记 ready，后台空闲更新进程已启动并确认持续运行；首份门控状态为 8 位近期活跃用户、1 个运行任务，因此继续等待。切换前还会核对固定服务镜像与冻结源码，成功激活后验证健康、挂载及资源配置，再持久更新五个服务的镜像引用。

## 2026-10-20 立即上线与上线后测试

用户随后明确要求“直接更新，然后测试”，撤销等待空闲的条件。已停止旧后台等待进程，在发布锁内重新验证冻结源码、固定镜像、原 Compose 及当前线上版本，再立即执行切换。授权记录为 `immediate-authorization.json`。这次不是在无人使用时上线，未伪造空闲观测。

第一次切换的五个服务已健康，但部署辅助脚本错误地按数组顺序比较挂载信息，触发自动回退，旧版恢复健康。已将比较改为按挂载目标和来源排序，仍逐项比较完整挂载元数据，未放宽实际挂载要求。修正后再次切换成功，原始失败状态和部署日志分别保留为 `immediate-first-attempt-status.json`、`immediate-deploy-first-attempt.log`。新容器的完整挂载和内存配置另记录于 `activation-container-preservation.json`，与原配置相符。

当前生产为 `0.8.0-20261019-223600`：WebUI 和四个 Worker 全部健康，生产 Compose 已固定到对应新镜像，持久挂载与内存限制保持不变。切换时存在的一个 Executor 容器 ID、镜像和启动时间完全一致，未重启。`production-verification.json` 和 `idle-update-status.json` 记录实际成功结果；更新模式标为 `user_authorized_immediate`。

上线后测试结果：

- `production-readonly-tests.json`：真实生产 WebUI 的版本、健康、首页及 13 个入口资源字节核验通过；四个真实生产 Worker 的鉴权、HTML、会话列表、模型目录、已有历史只读请求与 WebSocket ping 全部通过。没有修改生产对话或向上游发送测试请求。
- `production-bundle-tests.json`：四个线上 Worker 各自的四个修复 bundle SHA256 均与已验收候选一致。
- `postdeploy-compaction.log`：上线后重跑实际镜像的自动、手动压缩及继续回答隔离测试，两条路径均通过；仍使用本地模型替身，保留源历史，输出预算均为 16,384。
- `postdeploy-isolated-worker.log`：上线后重跑独立状态目录的新建会话、重命名、历史、搜索、鉴权及连接测试通过；独立启动约 1.7 秒。
- `postdeploy-log-summary.json`：本次成功启动后的容器日志抽查未见 Python traceback、ERROR、HTTP 5xx、连接失败或 OOM；五个容器 RestartCount 均为 0、OOMKilled 为 false。Worker 默认日志较少，不能据此断言所有历史会话没有业务错误。

实际生产会话列表各包含约 6,100～6,300 条，首次列表 RPC 约 1.56～1.97 秒；本次读到的历史首次读取约 1.13～1.18 秒，已有热历史约 1.5 毫秒。这是直接 RPC 的小样本，不能代表页面点击全链路，也不能视为加载性能已解决。没有做本轮完整 GUI 验收、真实上游压缩或付费模型测试；此前记录的 24 项适配器存量失败仍保留。
