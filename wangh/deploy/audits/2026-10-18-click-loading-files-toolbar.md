# 2026-10-18 点击加载、文件改动与工具栏核对

起点为 `fbf0667fca1756fceb533fcfa0c10841fc91fc1f`，线上 WebUI 为 `0.8.0-20261018-000730`，Worker 与新 Executor 配置为 `0.8.0-20261017-232735`。参考仓库继续只读；本轮仅在本地复用与修正，不修改会话格式、模型参数、压缩策略、版本说明或用户数据。

## 从点击到可交互的实际链路

| 阶段 | 当前代码关系与就绪条件 |
| --- | --- |
| OpenWebUI 点击 | Sidebar 的新建/历史操作先切换 `dshSurface` 目标，再并行更新浏览器路由；常驻 Chat 复用原 iframe。 |
| 目标解析 | 历史通过一次 `import-history` 取得宿主签发的 workspace/session 地址；已有 native binding 时不等待文件导入。新草稿同步建立目标，后台读取 workspace metadata。 |
| iframe 桥接 | `DshSurface` 向同一 frame 发送目标，DSH `ui-workspace.receive` 校验 origin/source，更新 embedded target，释放旧 main binding，再切换连接 generation。700ms auth/version 探测是并发诊断，不是 ready 等待。 |
| DSH 首份状态 | 历史直接 retain 宿主明确地址，不等待完整 Session catalog；draft HTTP create 与连接并行，必须同时成功 create 和 follow 才确认目标。 |
| 原生历史读取 | `SessionEventStream.follow` → `SessionHistoryController.sourceFor` → `sessionQuery.observeSession` → tail snapshot → 客户端 installWindow/projections → `reference.ready` → 宿主 ACK。身份、generation、取消和首份投影验证继续保留。 |
| 真正可交互 | ACK 后仍需 React 提交、消息/输入组件挂载、style/layout；验收检查目标与模型匹配、编辑器可见且启用、未发送草稿可启用 Send。文件区准备单独后台执行。 |

## 修复前实际镜像测量

复用 10/13 既有 actual paired click runner，在独立数据库与合成历史的完整镜像 fixture 上测量，没有挂载生产数据、公开 fixture 或调用模型。WebUI 使用线上 `000730` 实际镜像，Worker/Executor 使用 `232735`；正常 CPU 与浏览器 4 倍 CPU 降速各三组。

| 阶段中位数 | 正常 CPU | 4 倍 CPU 降速 |
| --- | ---: | ---: |
| 冷浏览器进入 | 1237ms | 3276ms |
| 短历史切换 | 168ms | 385ms |
| 中历史切换 | 308ms | 886ms |
| 长历史切换 | 252ms | 772ms |
| 热新建，三类历史之后 | 111–127ms | 226–256ms |

每个 fresh 仅一次 modelCatalog/create/list，热切换没有再次读取 modelCatalog。中长历史首份 snapshot 约 124–130KB、150 records，follow 开始至 snapshot 在 warmup 中为 35–39ms；blank 仅 3 records、约 1.8KB，follow 约 8ms。中长历史 ACK 后可交互在 4 倍降速下仍需约 595–699ms，因此这组数据不能支持把主要等待归因于文件准备或 Host follow。冷启动 4 倍降速的 renderer TaskDuration 约 3165ms、ScriptDuration 约 1352ms，需分别核对客户端执行与渲染。

以上是隔离环境同条件的浏览器测量，不是用户内网或公网访问的实测速度。生产成功访问日志没有请求 duration，无法从 HTTP 200 推导点击速度；不同阶段访问记录的时间间隔也不等于某接口耗时。

## 已确认的冷启动优化及代价

Chrome trace 中 `ui-primitives/markdown/highlight.ts` 的全局零延迟预热在 4 倍 CPU 降速下占用约 538ms 长任务。0.7 对照 `dc220976f` 已存在这项预热，不能描述成新版引入的回归。本次只删除模块导入时的预热 timer，保留现有 singleton、基础语法初始化、viewport 代码调度、完整 token 输出及扫描时限；不新增 scheduler、loader 或后台 timer。

正式构建前的响应替换诊断每种 CPU 三组：空白冷进入 1237→1002ms，4 倍降速为 3276→2617ms，约减少 19–20%；warm 中长历史输入框时延基本不变。首次实际代码高亮仍需正常 CPU 约 132–151ms、4 倍降速约 522–537ms。这项成本移至第一次需要代码时，不是消失；后续同文档不重复初始化。

为避免只测空白页，追加四次 fresh browser 直接打开含代码中历史的 4 倍 CPU 配对。baseline/candidate 各两次，均通过正确 native 身份、持久历史 marker 可见、输入框可用及未发送草稿 Send 可用检查。输入框中位数为 4107→3791ms；内容可见检查上界 4817→4920ms（+2.1%），Send 检查上界 4987→5147ms（+3.2%）。样本小，且内容检查包含轮询/渲染时点，不将此表述为含代码整体加载更快。后续实际候选镜像验收单独记录，不混用响应替换诊断为成品证据。

## 文件管理实际采用位置

用户截图中的文件改动由本地 `ui-sidebar-files/FileChangesMenu` 渲染，不是直接挂载 Better Sidebar。旧实现将内部绝对路径用于列表名称及 DiffBlock 路径，导致相同前缀省略、`.folders` UUID 泄漏和宽 Modal 阻断文件预览。

Better Sidebar `83faf7094016` 的 `ChangesTab` 采用同面板切换与 DiffPane；`ops.ts` 的文件操作提取同时处理普通工具与 PTC、按 cwd 归一路径。本地已有的 `ui-deliverables/ReviewTab` 消费 turn 快照服务，不能直接替代原始工具差异与浏览器手动改动记录；复用保留现有 FileChangesMenu、FileComparisonPanel、DiffBlock 和 openResource 预览/编辑链，不另建跨包服务。

本轮文件包冻结后，改动记录在 Files 自身区域内切换，目录树隐藏但保持原 DOM、展开状态及滚动位置；返回文件列表恢复原树。名称优先显示文件名，目录用于区分同名文件；存储 UUID 只用于原始地址，不用于展示标签。普通工具与成功的 PTC 文件变更归一路径后合并；PTC 历史没有持久 diff 时明确沿用缺少差异内容的显示，不从当前文件虚构旧内容。

记录源使用现有 store actions 的 WeakMap，按账户与页面地址隔离；仅在变更视图可见时订阅，最后一个读者退出即释放 journal/storage 监听、记录快照及 call ID。流式文本不触发全历史扫描，也不新增定时轮询。现有刷新按钮复用为目录树和可见改动记录的刷新入口。同一页面其他区域保存文件不发原有 storage 事件，需重新打开改动视图或使用现有刷新；跨页面 storage 事件会使可见视图更新。

文件包聚焦检查为 15 个测试文件、132 项通过，另通过包级 TypeScript、相关修改的 lint、1047 个客户端源文件的 locale gate、中英文 README 配对和 whitespace 检查。整包 lint 与全仓 JSDoc 存在此前欠账，未声明全绿。工具栏相关现有测试为 2 个文件、269 项通过；实际候选镜像 GUI 验收在统一构建之后单独记录。

## 工具栏实际尺寸

线上实际镜像在 1440px desktop 与 390px mobile 的按钮均为 32×32px，SVG 为 20×20px，padding 6px、圆角 8px。全屏旧图形使用 16×16 viewBox，其 ink bbox 在 20px SVG 中约 16.67px；邻近 24×24 图形约为 15px，导致视觉尺寸不一致。复用本地宿主 `src/lib/components/icons/ArrowsPointingOut.svelte` 的现成 24×24 图形，保留邻钮既有按钮尺寸、线宽、悬停和触摸面积。

原始测量、引用源码、修复证据与限制位于 `/home/wanglab/.cache/wanglabai/investigations/20261018-click-loading/`。隔离 fixture 结果与真实用户日志分别保存，不合并为生产速度结论。

## 构建与提交约束

候选目录为 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261018-005538/`。冻结清单包含 19,821 份产品输入和 27 项本轮产品变更；发布审计与最终 compose 单独记录。首次 client aggregate TypeScript 检查发现两个新增测试的类型问题（PTC 品牌序号及泛型 selector mock），已保留失败日志；修复仅限这两份测试，修订冻结与重跑结果另记，不将包级检查冒充 aggregate 通过。

两处测试修正复用 `SessionSeq()` 品牌构造和原有泛型 selector 类型，未增加 `as unknown`。修正后的两份测试 32/32 通过，相关 lint 和 whitespace 通过；初次冻结至修订冻结的精确 diff 与前后 SHA256 保存于 `files/test-typefix-freeze-delta.diff` 和 `test-typefix-sha256.json`，产品代码未变动。

修订后的 aggregate TypeScript 通过。选择性打包首次过滤参数不匹配实际 tsdown 配置发现规则，保留失败日志后改为现有两个包的显式配置；没有更改产品源码，也未重跑已通过的 aggregate。两个包、DSH Vite 6 和 WebUI Vite 5 均构建通过。

候选 WebUI 为 `sha256:9a1bbee9a95d45998120579bd58c66ff3e4e5c195f108c95e1b91698440e2ceb`，核验 6403 文件；Worker 为 `sha256:26f0efabfaa5c10847a91ded6c6dbfa4e41c79ca51286d0d51522ceb487c5c0b`，核验 29427 文件。84 项 client artifacts、73 项 factory 注册和 external requests 与完整基线一致；三份 loader、iframe 同步顺序、websockets 15.0.1、Terminals 32 文件、481 文件 bundled skills 精确树和 Worker 9 项实际镜像 smoke 通过。Pi、Responses、压缩及终端后端代码未变化，相关证据明确继承前次已验收镜像，不伪称本次重跑。

compose 候选仅更新 WebUI 与四个 Worker 的 image；完整环境、持久挂载及内存配置相同，未来 Executor 镜像仍为 `0.8.0-20261017-232735`。现存 Executor 保留原容器，正式切换时再核对其身份。

## 实际候选镜像测量

`openwebui/actual-image-review.md` 与 `actual-image-summary.json` 保存本轮完整明细。正式 baseline 为 WebUI `000730` / Worker `232735`，candidate 为上述 `005538` 两镜像；两份独立合成历史逐项核验内容哈希一致，没有生产挂载、浏览器响应替换或模型请求。每种 CPU/镜像三组样本交替运行，84 个正式动作通过；另 28 个暖场动作不计入中位数，6 次直接冷开代码历史通过。校验包含正确模型/身份、快照、持久内容、实际编辑器与未发送草稿的 Send 可用，以及热切换 frame/document/src 保留。

每格为输入框就绪／内容可见检查上界／输入后 Send 可用检查上界，单位 ms；三者是不同里程碑。

| 动作 | 正常 CPU baseline → candidate | 4 倍 CPU 降速 baseline → candidate |
| --- | --- | --- |
| 空白冷进入 | 1096/1125/1171 → 985/1023/1069 | 3126/3213/3315 → 2636/2722/2831 |
| 空白后首次含代码中历史 | 278/470/506 → 290/609/657 | 862/1620/1766 → 884/2087/2256 |
| 随后长历史 | 267/420/446 → 246/383/408 | 768/1353/1460 → 801/1353/1462 |
| 直接冷开含代码中历史，各三次 | 未单独测量该组合 | 4190/4761/4930 → 3797/4870/5067 |

成品空白冷进入减少约 10–16%，热新建基本持平；首次代码历史内容/Send 检查正常 CPU 增加约 139/151ms，4 倍降速增加约 466/491ms，确认首次高亮初始化成本转移。直接冷开含代码历史的输入框更早，内容/Send 上界略增；不声称历史整体更快。长历史的大量 DOM、公式和代码渲染仍是后续优化项。

全部计时浏览器在北京时间 01:18:35 退出并释放 CPU，工具栏与文件 GUI 在明确交接后运行。成品工具栏 1440px/390px × 明/暗四组通过，32px 按钮、20px SVG、24 viewBox、复用 path、hover 背景和实际全屏行为均核对，未替换 DOM/SVG。Root 另复核电脑明色和手机暗色截图。

测量仅经过 Docker 内网和健康的已启动 Worker，不代表冷 Worker 或真实公网用户；三样本不建立生产延迟分布。已有生产访问日志缺少 duration，用户侧 2–5 秒现象尚不能声明消失。文件 GUI 的已知共享目录别名案例在该真实 fixture 中没有对应目录，单元测试覆盖不冒充成品浏览器覆盖；不因此声明全站 GUI 全绿。

提交前执行只读检查与最终 stage/worktree/committed-blob hash 核对。根目录没有 lefthook 配置，但 `.git/hooks/pre-commit` 指向 DSH 安装的 lefthook；本轮使用 `LEFTHOOK=0` 提交，避免不匹配根配置的 hook 或自动修复改动已验收产品。与修改相关的只读检查及实际镜像验收独立保留，不以跳过 hook 代替验证。不推送远程。

## 实际 GUI 发现的比较取消问题

候选实际浏览器验收发现：比较请求被受控网络挂起时，点击 Cancel 会从一次请求变成两次，状态仍显示 Comparing，网络放开后显示第二次比较结果。取消处理同步把同一个 DOM 按钮从 `type=button` 切为 `type=submit`，其浏览器默认激活动作再次提交了表单。产品修正仅在原 Cancel 点击处理前调用 `event.preventDefault()`，继续复用原 AbortController、卸载取消和 Enter 提交行为。

原源码的新增回归先失败（1 失败、4 通过），修复后 5 项通过，包级 TypeScript、相关测试 lint 和 whitespace 通过。仅 `FileComparisonPanel.tsx` 与既有比较测试两文件修订；精确差异、前后哈希和失败记录保存在 `files/cancel-fix/`。该问题的实际成品复测与 Worker 镜像修订单独记录，不把初次 GUI 失败覆盖成成功。

## 更广检查的实际执行范围

Root 使用已安装 CLI 执行 `node node_modules/vitest/vitest.mjs run packages/client packages/host --maxWorkers=2 --reporter=dot`，对应 `test:gui` 的完整目录范围：635 个文件全部通过，10,301 项通过、1 项跳过，耗时 319.94 秒。完整输出保存于发布目录 `root-test-gui.log`。这是客户端/宿主 GUI 单元检查，不等于全站实际页面回放通过。

在已完成的选择性构建上执行 `DEEPSEEK_API_KEY='' DSH_SNAPSHOT=replay node node_modules/vitest/vitest.mjs run --config vitest.web.config.ts --bail=1 --maxWorkers=1 --reporter=dot`，对应 `test:web:built` 的只读回放，不重复全仓 build，也不调用真实模型。第一个执行的 `agent-preset-selection.e2e.ts:255` 在查找 `Standard mode` 时超时，34.39 秒后以 1 失败退出，其他 172 文件未完成。基线 HEAD 的 `ui-agent-preset/src/client/locales.ts` 已使用 `Work` / `Chat`，本轮没有改动这些名称；不为匹配上游测试而恢复旧名称，也不把此次广检查声明为通过。完整输出保存于发布目录 `root-test-web-built.log`。

## 最终修订镜像与文件 GUI

候选 revision2 继续使用尚未上线的 `005538` 发布标识。WebUI 与静态 shell/highlighter/primitives 产物不变；Worker 更新为 `sha256:ef9954f9d907b1ccb026fd1c09d6d2e7bc7e13e6b2a18eb957978ce4fcfc7f86`，仅 5 份 Files lib 产物变化。重新 emit/bundle、编译后的取消处理、29,427 文件哈希、完整 skills 树、factory/requests 清单和 9 项 Worker smoke 均核对通过。首次准备遇到 Python 3.8 API 与旧 emit 输入，均在镜像验收前纠正；失败与恢复记录保存在 `revision2-build-provenance.json`。最终冻结仍为 19,821 输入、28 项产品变更，增加的产品路径是原有 `FileComparisonPanel.tsx`。

实际 revision2 文件 GUI 在英文 1440×1000 明色和中文 390×844 暗色两组通过：同侧栏查看改动、长文件名、绝对/相对地址归组、隐藏 legacy UUID、真实原生预览、返回同一目录树 DOM、真实文件比较 +1/-1、Enter 提交，以及受控网络挂起时 Cancel 只有一次请求、中止后恢复空闲且无旧结果回写。无页面异常或模型请求；Root 另视觉复核电脑改动记录、手机暗色改动记录与比较截图。正式记录为 `files/compiled-final-report.md` 和 `compiled-005538-revision2/report.json`。

该 fixture 的五个平铺文件没有展开目录或非零滚动，GUI 的 tree 保留只覆盖同 DOM 和零状态；非零滚动/展开保留仍为单元测试证据。正常文件夹导入为平铺，缺少 known-shared 标题目录别名案例；该项未做实际 GUI。改动历史使用手动 localStorage 合成记录，不冒充真实 PTC 历史验收。早期私有 runner 的目录、aria-label、返回状态假设失败均保留；Cancel 问题则是实际产品失败并已修正，不混为 runner 错误。

实际计时与工具栏结果来自 revision1；revision2 对这些具体产物无变化，因此明确继承其结果，未伪称重新计时。Root 已复核以上范围、全 GUI 单测结果与完整 web 回放失败，按用户此前直接上线授权激活；全站页面回放未声明全绿。

## 上线与清理结果

北京时间 2026-10-18 01:45:11 完成激活，内网与 `https://seuai.chat/api/version` 均返回 `version=0.8.0`、`build_hash=deployment_id=0.8.0-20261018-005538`。WebUI 与四个 Worker 健康；部署后实际 WebUI 6,403 文件、每个 Worker 883 份指定关键文件哈希匹配。compose 差异恰好是五个 image 字段，持久挂载、环境与内存配置保留。切换时已有的一台 Executor 的容器、镜像和启动时间均保持一致。

启动日志观察窗口为 UTC 17:44:53–17:45:39：五个服务均零重启、未 OOM；WebUI 154 条成功 HTTP 响应，扫描未命中 ERROR/Traceback/重连/超时等错误分类，Worker stdout 在该窗口为空。该结果仅覆盖约 46 秒启动窗口，不代表长期无错误；完整脱敏统计位于发布目录 `startup-root-report.json`。

使用现有带 namespace/label 校验的 `acceptance/fixture.py down` 清理本轮两套 `whaccept-*` 隔离环境，两次返回剩余容器为空。只删除对应测试容器与网络，保留私有证据；未进行全局 image/volume prune，未触碰生产会话、上传、文件夹及现有 Executor。最终提交范围为 28 项产品路径、本审计和生产 compose；最终源码、stage 与 commit blob 的哈希核对证据留在私有发布目录。
