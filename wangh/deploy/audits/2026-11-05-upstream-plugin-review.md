# 2026-11-05 上游核心与 Context 插件复核

本报告在 2026-11-06 完成，沿用本轮任务指定的 2026-11-05 文件名。比较只读参考仓库与当前本地源码；没有修改参考仓库，没有整体升级 DSH，没有变更上游锁定版本，也没有构建或部署。本地仍是 alpha.1 基线加选择性回移，不能仅凭版本号判断新功能缺失，也不能把它称为完整 rc.1。

## 参考与本地基线

| 项目 | 本轮读取的参考 HEAD | 本地基线或适用范围 |
| --- | --- | --- |
| OpenWebUI | c38885a1a737da4968f157092f304f3b5481d0bf / 0.13.0 | 根项目包含既有本地适配，按实际函数比较 |
| DeepSeek Harness | fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159 / 0.2.2-rc.1 | wangh/deploy/upstreams.json 和 wangh/runtime/dsh-source.json 固定 5badb15009ae1756c3afe0ae0cef1faafc290ccc / 0.2.1-alpha.1 |
| OpenTerminal | 5c6c2f8aab97a84b7730a0e416fa03c048f9daa1 | 本地锁定 3994f0939b6535d68ff2bd7c082c2a274e133e42 / 0.14.5，另有本地补丁 |
| Terminals | 16a96e1f68eef4027613f394d845f1d28cb56f43 | 本地锁定 9221b3b74951421e8b4ec64801a3a8b2c26e05e8 / 0.2.5，另有本地补丁 |
| DSH Desktop | 66db9993b14ecf407fe8df942a4db9432a453316 / v0.31.0-beta.1 | 当前 WebUI 与容器执行器没有对应 Tauri 原生服务 |
| dsh-context | 61dc411af571bc194925301b1e813ea1c439ce83 / 0.82.0 | 当前运行配置与源码未挂载该插件 |

## 本次独立回移

| 上游来源 | 本地修改与行为 |
| --- | --- |
| OpenWebUI dd6720c52 | backend/open_webui/utils/payload.py 的 stop 转换改用 latin-1 + backslashreplace 后解码 unicode_escape。保留中文、日文、emoji、Latin-1 字符，并继续解释用户配置的换行、制表符和 Unicode 转义；原先 UTF-8 字节直接解码会破坏非 ASCII 文本。模型参数与 custom_params 使用同一路径。 |
| OpenWebUI 1d5373066 | backend/open_webui/utils/telemetry/metrics.py 仅在解析到路由模板时记录 http.route。404 等未匹配请求不再将原始请求路径写入指标标签，避免用户可控路径造成无限指标序列。方法和状态码照常记录。 |

新增 test_payload_stop_sequences.py 的六项覆盖字面 Unicode、转义、混合、ASCII、空列表与 custom_params。新增 test_telemetry_metrics.py 通过真实 FastAPI 请求验证 /items/{item_id} 模板、未匹配 404，以及 counter 和 histogram 不携带用户路径。

验证命令：

    PYTHONPATH=/tmp/wanglab-upstream-telemetry-deps:backend .venv/bin/python -m pytest -q backend/open_webui/test/unit/test_payload_stop_sequences.py backend/open_webui/test/unit/test_telemetry_metrics.py

结果为 **7 passed**。首次直接运行因本地 .venv 缺少 opentelemetry.exporter 在收集阶段失败；随后将 backend/requirements.txt 已固定的 opentelemetry-sdk==1.40.0、opentelemetry-exporter-otlp==1.40.0 及依赖装入临时目录，用上述 PYTHONPATH 运行成功。未修改共享 .venv、依赖声明或锁文件。两个生产文件及两个新增测试的 git diff --check 通过。

## DSH 当前已有行为

下列结论来自源码核对，不把过去审计中的测试结果计为本轮重新运行：

- ContextMeter.tsx 已消费 contextPressure 与 contextBreakdown，显示估算/实际占用、系统/工具/消息分项、剩余量，以及压缩期间持久状态、前后占用和差值。hook 顺序稳定，模型失去容量信息时关闭旧面板，并支持 Escape 和点击外部关闭。
- token-meter/src/usage-projection.ts 的压力计算采用输入、缓存读取和缓存写入；输出不计入输入窗口压力。每个 turn/step 只有一个 usage 替换槽，重试清除旧槽，后续采样替换旧值；tokenUsage stateVersion 为 3，contextPressure 为 7。
- StatsPills.tsx 与 TurnUsagePanel.tsx 已显示会话及单轮输入、缓存读写、输出和缓存命中。token-format.ts 防止部分命中舍入成 100%。session-stats/src/projection.ts 从实际流首 token 时间计算 TTFT，不需要另装插件才能取得这一指标。
- session-controller 的 manager.ts 已有单调 ready、resident 身份缓存、引用所有权、连接内基线刷新 single-flight、失败重试及重连 cut 失效；service.ts 的取消只释放对应 waiter，retain/release 使用 finally 收尾。
- connection.ts 已按 generation 管理连接、先取消旧源再替换，具备指数抖动退避、离线暂停/恢复、手动重连和重入保护。
- compaction-basic/src/config.ts 保持 pressureConfirmations 默认 **3**，index.ts 保持按目标统计连续压力观察。没有将一次高压观察改为立即压缩。

这些路径的存在证明已有相应机制，不能单独证明本轮首屏延迟、长会话性能或断线恢复时间已改善。

## 需要成组适配的 DSH 增量

| 上游提交 | 核对结果与后续边界 |
| --- | --- |
| eb1713f856：released projection 保留 checkpoint | 有实际价值。新上游在插件卸载后保留 predecessor 的最后 cell，仅供 checkpoint 使用；实时 snapshot、drive、restore 排除已释放单元，重新注册相同 key 时重折日志。可避免卸载顺序导致完整缓存记录被不完整 checkpoint 覆盖。 |
| 同一项的本地 API 差异 | 本地 session-projection 仍是同步 register() 返回清理函数，最后引用释放会删除 registrations 和对应 cell；新上游使用 ProjectionHandle 与异步注册。不能仅复制新版 index.ts。需要同时适配 registry/cache 生命周期，并用卸载后事件不推进旧 cell、重新注册、空会话重启后标题/列表元数据保留等回归验证；本轮没有宣称修复。 |
| 51856c3f4f：SSH repository-cache 网络失败可重试 | 需单独核对本地 plugin-market 的错误分类与实际安装路径，不能将所有安装失败放宽为重试。 |
| 9005026ea6 / e5269b3bd6：插件安装与检查诊断 | 本地已有日志和兼容性回退，但本轮未证明与新 operations/github-connection 全量等价，列为定向跟进项。 |
| 2c990f0b14 / 0e8bfc1b9d：CSS anchor 与 viewport 定位 | 上游涉及定位 primitive 和多个 consumer 的配套变化。本地已有 anchored JS 定位，不孤立搬运 ContextMeter 的新 CSS 声明。 |
| 9eee00fa7d / 4955eaa680 | continuation receipt 与 Assistant streaming visibility 属于本轮其他工作范围，未在此处编辑或重复计入独立修复。 |

## dsh-context 0.82.0

在 wangh/dsh/apps、wangh/dsh/packages、wangh/runtime、src 和 backend/open_webui 非文档源码中没有找到 dsh-context、contextTimeline、contextActivity 的挂载或消费。本地内建 ContextMeter 与统计投影承担当前展示；这不能描述为已同步整个插件。

插件 package.json 与 docs/compatibility.md 声明的验证下限为 0.2.0-rc.2+、0.2.1-rc.2+、0.2.2-rc.1+，不包括本地 alpha.1。选择性回移不能自动满足整个插件的契约。

| 插件变化 | 本地适用性 |
| --- | --- |
| c52d1c4：detail 通过 retained registration handle 读取 | 依赖较新的投影注册 API。本地仍是清理函数 API，不能直接搬入。 |
| 557251e / 91701f4：会话列表移除 timeline/activity/header epochs，详情独立路由 | 列表保持轻量、详情按需读取的方向有参考价值，但本地没有该插件列表或详情协议，不能以删除不存在字段的方式宣称优化。 |
| 2fddedf：TTFT 对齐真实首 token | 本地原生 sessionStats 已使用流首 token；不额外安装第二套 fold。 |
| coldRead.ts：FIFO 串行冷读，V8 堆使用达到上限 2/3 时跳过 | 若后续引入完整 Context dashboard，应连同详情协议评估；本轮不为现有 meter 添加重复历史读取。 |
| head-only contextTimeline v38、shadow fold 与 detach 清理 | 属于完整插件的持久化/详情性能设计。新增该面板时需一起处理兼容性、缓存和生命周期，不能只取一个状态版本号。 |

## OpenWebUI 与终端补充核对

- OpenWebUI aa1326eae 的 response.incomplete 用量处理已存在于当前工作树的 middleware.py，包含 provider_response_id 与完成事件的配套测试；该改动由其他工作项维护，本报告不重复修改或宣称运行其测试。
- OpenWebUI fa09d7464 将新版 YdocManager 的 MAX_DOCUMENT_SIZE 从 2MB 调整到 16MB。本地 YdocManager 是更新列表/滚动压缩结构，没有该大小门槛；不能只新增一个常量就声称修复了本地大文档问题。
- OpenWebUI 47934d1cc 保留终端 policy 中未暴露给编辑器的配置。本地没有该上游 AddTerminalServerModal.svelte / buildPolicyData 实现，当前 ConnectionEditor 另有本地适配，不覆盖其他工作项正在修改的编辑器。
- 当前 Terminals proxy.py 已对流式响应设置 BackgroundTask(upstream_resp.aclose)，配套 test_proxy_stream_lifecycle.py 已在工作树；没有重复回移。OpenTerminal BoundedLogWriter 已有批量/定时 flush、静默尾段 flush、锁和有界轮转，生命周期测试也由其他工作项维护。
- 新上游 OpenTerminal 13afaba 的增量 LogReader 会保留字节位置、识别 inode/截断并处理未完成行，它与 writer 批量 flush 是不同功能；本轮没有把 writer 已更新误写成 reader 全量同步。浏览器路由和终端服务整体升级涉及另一套执行能力，不附带启用。

终端相关段落是当前工作树源码复核，不继承其他工作项尚未报告的测试结果；上游锁定版本没有因这些选择性修改自动提升。

## DSH Desktop 的适用范围

| 提交 | 处理 |
| --- | --- |
| 960cf0b0：以 Electron Node mode 替换独立 Node runtime | 属于原生桌面启动与运行时打包，当前浏览器/容器链没有同一宿主，不复制其 Rust/Electron 启动逻辑。 |
| 58e72605：迁移数据根时重写内部绝对符号链接 | 路径组件比较、内部链接重定位、保留外部链接是后续真正数据根迁移可采用的原则。当前没有对应 Desktop fs_ops 服务，其他工作项负责工作区移动，未在这里增加 Rust 服务。 |
| 7b8fe0ec：备份权限与索引完整性 | 当前没有相同原生 archive/retention 服务，不将其视为本地备份已修复的证据。 |
| 0585a153 / 3025f3c3：下载串行化、取消清理、崩溃下载回收 | 原生更新安装器机制，当前容器发布链没有对应安装器。 |
| c64caff9：AppImage NSS/OpenSSL/krb5 环境 | 不适用于当前容器部署。 |

## 保留约束与验证限制

本工作项只修改两个 OpenWebUI 工具函数、各自定向测试和本报告。没有修改压缩策略、480 默认读图压缩、用户隔离、图片生成例外、会话数据格式、部署配置或版本说明。其他代理的在途修改保持原样，不能将整个工作树的差异归于本报告。

本轮实际执行的验证是上述两个 Python 文件的七项测试与限定文件 whitespace 检查；未运行全套 GUI、端到端、DSH 全量类型检查或性能基准，未调用付费模型。对于 API 成组变更、原生桌面服务和未挂载插件，记录了适配前提与缺口，没有用旧审计通过记录替代本轮验证。
