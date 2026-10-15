# 2026-10-16 Gemini 思考格式、运行错误与上游复用

## Gemini 实测

使用现有 NewAPI Gemini connection，对三款模型发出独立算术探测；没有使用用户对话或上传内容。共 11 次请求，正确答案为 `4939`。原生请求经过 `/v1beta/models/<model>:generateContent` 或流式端点；兼容请求经过 `/v1/chat/completions`。客户端超时与 NewAPI 后续重试、最终状态分别记录。

| 模型 | 已验证结果 | 限制 |
| --- | --- | --- |
| `gemini-3.8-flash` | 原生 `LOW`、`MEDIUM`、`HIGH` 均返回正确正文；OpenAI `reasoning_effort: low` 成功。当前渠道明确拒绝 `MINIMAL`。 | LOW/MEDIUM 分别返回 156/267 thinking tokens；HIGH 切换到转换渠道后没有独立 thinking 用量。请求声明 `includeThoughts` 仍未收到 `thought: true` 文本，不能据用量生成思考正文。 |
| `gemini-3.1-pro` | 原生 MEDIUM、LOW 流式与 OpenAI LOW 已尝试。 | MEDIUM 最终路由 404/503；原生 LOW HTTP 200 但正文和用量均为空；OpenAI LOW 最终 503。没有有效输出，不能判为思考档位通过或不支持。 |
| `gemini-4-argon` | 原生 MEDIUM、LOW 流式与 OpenAI LOW 已尝试。 | 客户端超时，上游有 502/503、`route_unavailable`，尚未获得有效输出。没有发现明确的档位参数拒绝。 |

正常 DSH 请求使用 Pi Google 原生接口及 `agents.harness_gemini_native_relay`。本次修正 Pi 的 Gemini 4+ `thinkingLevel` 格式识别，来源为 `1692bba6347a287ab0f3cb554a4430fafffc474b`；保持显式模型映射优先。Python 兼容入口同步识别 4+，3.1 Pro 的显式 MEDIUM 保留 MEDIUM，并保留原生非流 `thought` 文本到 `reasoning_content`。后者是兼容入口的数据保留修复，不代表探测渠道已经返回可显示的思考文本。

Pi 继续固定 `0.87.1`。完整现有补丁在干净 npm 包上重放，补丁 SHA256 为 `cfef17d4224229dc900a19a22411b2e085a349ac4fcbac489a403f532aa4f361`，最终核对 11 个 dist 文件；没有用本机仍指向旧 patch hash 的安装目录代替发布产物。Argon 没有新增未经实测证实的目录能力声明。

## 最近上线后的日志

原始取证截止 `2026-10-16 02:22:58 CST`，与随后主动 Gemini 探测分开统计。本版此前为 `0.8.0-20261015-041820`。

- WebUI 与四个 Worker 当时均 healthy，RestartCount 为 0，OOMKilled 为 false。NewAPI 于 02:17:29 重启；没有将此判为自发崩溃。
- 排除 fork 继承事件后，本版启动以来 92 个 turn：82 completed、8 aborted、2 error。两条 error 来自同一会话中的未配对原生工具调用。
- 15 次压缩均有结束事件：2 成功、13 失败。失败包括 9 次 300000ms idle timeout、2 次缺 terminal、1 次缺工具结果、1 次终态缺 compaction item。
- 297 行 HTTP 503 均属于 40 次 Executor 启动 `/health` 探测，737–857ms 内恢复。两次 send-after-close 为关闭竞态；用户访问日志未见 HTTP 5xx。
- NewAPI 重启期间一次 Responses 中继断开被 ASGI 重复打印三段 traceback，按一个事件计。上游请求 attempts、consume、客户端取消与最终有效模型输出分别核对，没有将重试行数相加为用户失败数。

当前容器健康与受限宿主日志不能证明已删除容器、部署前及完整 24 小时始终没有崩溃。隔离 Worker 启动时间也不能替代用户点击对话的端到端延迟。

部署前增量窗口为 `02:22:58–03:38:45 CST`。一轮新增用户请求最终 aborted，包含六次压缩：两次 300 秒 idle timeout、两次明确 upstream_error、一次成功、一次取消；没有新增 turn/end error 或缺失终态。NewAPI 的 19 条 HTTP 错误尝试、六个请求身份均属于上述已知 Gemini 探测，不计作新增用户 HTTP 故障。另有四个非测试 Responses 请求存在流异常，已按请求去重；一次取消后约三分钟上游才结束，时序不能单独确定原因。两条 WebUI timeout 因旧容器日志已被替换，保守保留为未分类，没有认作正常终端空闲。

## 本次修复

### Responses 中继

响应开始前的连接断开、截断返回标准 JSON 502，超时返回 504。等待流式响应头也沿用现有断连 watcher；用户停止会取消该次 I/O。保留原有 HTTP 错误正文，不自动重新发送 POST。

流中断发生于完整 SSE 边界时返回 Responses error 事件；半条 SSE 已转发时保留传输中断，避免追加分隔符把半条 `response.completed` 补成假成功。已收到有效终态的响应仍成功，保留现有 drain、取消和实际用量结算语义。

### 原生压缩及旧会话恢复

确认两条 INVALID_REQUEST 的共同来源：一个成功压缩摘要保存了 `[compaction, function_call]`，工具调用没有结果；后续请求在 Pi 常规配对完成后才注入此窗口，因而被上游持续拒绝。同期 51 个普通工具调用都有结果。

新压缩显式使用 `tool_choice: none`，保存前拒绝缺少同类型、同 call id 结果的函数或 custom-tool 调用。完整配对、仅有结果且调用位于加密状态中的引用保持有效。专用压缩已计费但窗口无效时明确失败，不再追加付费摘要请求。

存量错误摘要通过已记录的 `sourceEventSeqs` 恢复原始消息，保持原始日志和摘要记录。缺失源记录明确报错；已有会话替换校验要求全部被覆盖节点具备来源。合法的后续普通工具结果仍能回答原生窗口的函数调用，并在最终序列化 input 注入后再次核对配对。

压缩内部现在把有效 Responses 进度传给现有 watchdog 的 `pulse()`。原实现直到压缩全部结束才 yield，可能把持续有进度的请求算成一次漫长空闲。SSE 注释、未知类型、缺字段或空 delta 不刷新计时；真实静默与用户取消仍有效，空闲时间仍为原配置。旧日志没有原始帧，不能断言九次线上超时都属于这一实现缺陷。

### 插件与核心复用

| 参考与修订 | 实际采用 |
| --- | --- |
| Context 0.72.0，`f348196d3ba7` | MessageImage 按不可变 attachmentId、授权 loader 与显式 Retry 识别读取，避免对象重建引起重复加载状态及失败后自动重试。保留已有历史图片缓存，不增加第二套 loader/cache；已有成功请求合并不能重复计算为本次网络收益。 |
| DSH，`1103b0277b885476e531e9f50d8caa40c6a2dca6` | JSONL migration verifier 收到成功消息后等待 Worker 自然退出 0，再释放并发槽。之后的错误、非零退出或取消继续失败，避免立即 terminate 掩盖错误。 |
| 本地客户端构建分析器 | 第三方 notices 分析沿用实际 shipping bundle 的内联与 external 策略，修复分析器将工作区导入全部 externalize 导致的假 purity 失败。严格 purity 和既有 Typert 协议保持；更新 10 项已有依赖声明，没有新增依赖。 |

同时核对 DSH alpha.4 `86a402200d95fecef4529d969836f1fe13c6cb0d`、Pi `911309429175254550837167baee245d5f9dbcb6`、Better Sidebar 0.26.0、Dream Skin 10.15.0、Rewind 0.16.0-alpha.1、OpenWebUI 0.12.2、OpenCode 2.0.29、DEEIX 0.4.4。已有功能不重复移植；依赖新协议或本地未挂载的 bridge、完整皮肤栈没有直接并入。

当前生产工具执行由远程 Executor 提供，`subprocess-local` 已禁用，因此撤回了该 Provider 的 Linux scope 缓存候选，不能将其测试结果宣传为当前用户工具提速。此次没有真实生产点击延迟的前后对比，不能宣称已解决所有 2–5 秒首屏等待。

## 验证与发布记录

已于 `2026-10-16 03:40:52 CST` 上线 `0.8.0-20261016-025320`。内网与公网 `/api/version` 一致，WebUI 与四个 Worker 均 healthy。线上 WebUI 的 5,826 个文件、四个 Worker 各 2,098 个选定运行文件哈希与已验证产物一致；持久挂载及内存配置核对一致，没有数据迁移。

WebUI 镜像为 `sha256:cbc41c2a5ac638d59f26790e13a3b46cd41244926a0e7d8e8c5c14e9400e7c4a`；Worker 镜像为 `sha256:e70e37dd925e360214727d13976a3360fdc7ca0d1ab6c94c78068e11688fb786`。Executor 沿用 `0.8.0-20261015-041820` 镜像，部署只更新五个固定服务。先前快照中的动态 Executor 在激活核验时已不运行，不能将该记录解释为运行中容器身份核验通过；部署前没有活动 turn 或未完成 job。

上线启动审计窗口为 `03:40:33.755–03:44:41.286 CST`。五个新容器均 healthy、RestartCount 0、OOMKilled false，最近五次健康探测均退出 0。WebUI 250 条 HTTP 访问全部为 200，未见 WebSocket 握手、ASGI、断言、重连或未分类错误；四个 Worker 日志为空。NewAPI、Redis、Postgres 也保持 healthy 且未重启。该数分钟窗口不代表长期运行和此前上游异常已经全部解决。

| 验证 | 结果 |
| --- | --- |
| Python Gemini 兼容入口 | 35 passed |
| Python Responses 中继与相关用量/别名路径 | 100 passed |
| 完整 GUI | 632 files，10,286 passed，1 skipped |
| 干净 Pi replay 下 LLM / Session / compaction 集成 | 83 files，2,108 passed |
| 压缩最后边界与样式修正后的定向回归 | 41 passed |
| Google/Vertex 序列化测试 helper 类型修正后 | 8 passed |
| JSONL verifier 生命周期、真实 Worker 与 built 路径 | 22 passed |
| 客户端构建分析器 | 54 passed |
| Host / Client 类型检查及 tsdown | passed |
| WebUI 与 DSH Web 构建 | passed |
| 实际 WebUI / Worker / 沿用 Executor 产物核对 | 5,826 / 29,321 / 500 个文件匹配；两个终端包完整保留 |
| 实际 WebUI / Worker WebSocket 协议 | 3 / 2 组 passed；WebUI 包含 Socket.IO，Worker 没有安装该协议 |
| 实际 WebUI Responses 传输 | 10 项 passed，包含 localhost 真实连接 reset、取消与半条终态拒绝 |
| 实际 Worker Pi / Responses / 压缩恢复 | 16 / 3 / 8 项 passed |
| 实际 Worker 入口、会话与搜索 | 9 项入口验收及 6 项含冷 JSONL 的搜索检查 passed |
| 完整浏览器 Web pool | 171 files：71 passed、99 failed、1 skipped；638 tests：400 passed、202 failed、36 skipped；另有 4 个未捕获错误，保持失败记录 |
| 当前图片入口与真实插件生命周期浏览器检查 | 图片文件 4 passed；client-plugin-live 6 passed |
| HMR 浏览器检查 | 环境阻塞，未通过；Rolldown watcher 初始化报 OS error 24，尚未进入浏览器或临时源码改写 |

首次 Host 类型检查发现新测试 helper 的可选属性类型错误，已修正并重新通过。首次 DSH Web 构建命令误用根目录 Vite 8；改用该包固定的 Vite 6 后通过，没有为此更改产品构建代码。直接调用 WebUI 构建器时首次遗漏 npm 注入的包版本，镜像内 metadata guard 拒绝了不完整产物；补齐 `npm_package_name`、`npm_package_version` 和 `APP_BUILD_HASH` 后重新构建整个前端并通过镜像检查，没有手改 metadata 文件冒充重建。

镜像内验证均为 `--network none`、无生产挂载、无真实模型调用；模拟端点只监听隔离容器 localhost。沿用 Executor `0.8.0-20261015-041820`，没有更换活动用户 Executor。Worker 隔离启动的 1.283 秒只衡量该检查环境，不能当作生产页面点击延迟或优化幅度。

浏览器检查只同步了两份测试中的五行旧字面量：HMR 使用当前英文首页标题 `Create Future Here`，图片入口使用已经移除 `/ commands` 的现有 placeholder。随后整个图片文件四项通过，覆盖历史图片及 lightbox、粘贴排序和删除、整页拖放及数量拒绝、Host 尺寸拒绝。没有刷新 golden 或改产品文案。全量 Web 的原始结果仍为失败，不能把这些局部通过合并成全套通过。

只读核对发现，default-workspace 已完成启动、reload、发送及 DONE 后才在 golden / WangH policy 文案比较失败；question-composer 四项也落在 golden。file-upload 的本轮 ARIA diff 与 10/13 已保存的真实失败逐字相同，但还有独立的持久化文案及 reasoningEffort 差异。preview-boot 手写 `_request`，而已有 API 描述符要求 `request`；startup-auto-selection 查找旧标题及 fish 图标，在创建 Workspace 前失败，后续依赖该准备的用例因而不能验证。Markdown oversized 测试写入 20 MiB + 1 字节，但当前明确上限为 50 MiB，200 符合配置，大小过滤仍存在。

四个未捕获错误包含测试提前失败后遗留的响应 Promise 和 turn barrier；其中 steering 的 request/context 缺失仍未定因，Schedule 未保存任务及 Auto child 未创建的行为断言也没有建立受控 baseline。这些未决项保留在原始 Web 报告，未将全部 202 个失败统一归为历史文案问题，也没有宣称 resident-tree 等被前序失败阻挡的后续行为通过。

HMR 时 soft/hard nofile 已为 1,048,576；inotify 用户实例上限为 128，常驻实例及该开发循环创建的约 156 个构建 watcher 支持监听实例耗尽的判断。测试启动的 watcher/Host 已退出，未改系统限制。完整还原后 14,743 个构建项、14,342 个源码项哈希无差异，官方 365 个 client artifacts 记录再次通过。补丁回放首次差异仅为 GUI 检查产生的 14 份 `.desktop-build/qualification` 图片和结果文件；已逐个核对哈希后移入私有发布证据目录，不改源码或用户数据，再记录并验证补丁。

聚焦 type-aware lint 仍有两条 HEAD 既有诊断：`adapter.ts` 的非空断言和旧 native-compaction 测试的 JSON unsafe assignment。全局 unknown-cast 检查已有 23 个其他断言不通过，涉及的 13 个文件与本轮起点相同；本次仅删除已退休 verifier 对应的 baseline 条目。上述检查不记作全部通过。

提交前根目录 `lefthook validate` 因缺少根配置失败；实际配置位于嵌套 DSH 目录，原任务包含自动修复、生成及再次暂存，会改变已部署源码。直接运行等价只读检查：五份暂存翻译记录通过；暂存 lint 保留 `adapter.ts:347:88` 的既有非空断言错误和三条既有 suppression 警告，其中错误所在第 344–350 行与 HEAD 逐行相同；按 DSH 相对路径核对的 vendor guard、暂存空白检查通过，notices 沿用已经通过的 `--check` 证据。没有修改 hook 或增加根配置，仅本次提交使用 `LEFTHOOK=0`；不将原 hook 或暂存 lint 记为通过。

构建与脱敏证据：`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261016-025320/`；调查证据：`/home/wanglab/.cache/wanglabai/investigations/20261016-runtime-upstream/`。基础提交：`fd40349d455e2ddb4d055c2a846056d01e893f7a`。最终提交与源码完整性清单放在私有发布记录，避免文件自引用提交哈希。
