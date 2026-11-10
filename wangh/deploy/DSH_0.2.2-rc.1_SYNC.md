# DSH 0.2.2-rc.1 完整迁移状态与后续更新手册

更新日期：2026-11-10。本报告描述隔离候选的完整三方迁移，配套功能决定、证据与云服务边界见 [采用评估](DSH_0.2.2-rc.1_ADOPTION.md)。这两个文件是本轮人工维护的报告入口；过程日志、机器矩阵和旧报告归档留在 artifacts，不能把历史记录当当前结果。

## 1. 真实版本身份

| 对象 | 固定身份与状态 |
| --- | --- |
| 旧上游基线 base | `5badb15009ae1756c3afe0ae0cef1faafc290ccc`，`dsh-v0.2.1-alpha.1` |
| 迁移开始时冻结的本地 ours | `b77073675405ea94259ee6e8bd1e6f185280eb2a`，包含既有 Wanglab 前端与云适配 |
| 本轮目标 theirs | **`dsh-v0.2.2-rc.1` = `66491b05e3f05ad35bcdd4f6cd7ed26041d9e3db`** |
| 不作为目标的 master | `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`；位于 tag 之后，不能叫真实 rc.1 |
| 完整候选源码 | `/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/dsh`；在真实 rc.1 上整合本地能力，已发布隔离stage，未上生产 |
| 证据目录 | `/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts` |
| 主树及生产 | 冻结候选20489路径已真实转入主`wangh/dsh`；metadata已锁真实rc.1，overlay replay及全部source check通过。主生产仍为`054830`，未做生产部署 |

主树已采用新Agent/Session/Store/ChatFlow/Factory/API与依赖合同；“只选择性回移、没有迁Agent、没有ChatFlow”的旧结论不再适用。源码转入、metadata收敛、独立stage测试发布与生产部署各有独立状态，不能由源码版本推定生产已升级。

真实 rc.1 的运行链要求 Node `>=24.9.0`、pnpm `11.28.5`、pi-ai `^1.3.0`、Cordis `4.1.0`、cosmokit `1.9.0`、schemastery `3.19.0`、loader/hmr `1.1.0`。运行时和构建阶段需一起检查；交互 shell 的 Node 版本不能替代镜像构建阶段证明。

## 2. 合并口径与逐文件证据

三方输入固定为上表 base/ours/theirs。冲突集共491路径，其中263是UI冲突；421个冻结本地UI路径、28个runtime合同重整路径、全部冲突、触屏hover/preview及额外语义修正的最终并集为748路径，包含最后的工作目录initiator源码、测试和README pair。

机器证据：[JSON 矩阵](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-adoption-final-matrix.json)、[TSV 矩阵](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-adoption-final-matrix.tsv)、[可重跑审计脚本](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/build-ui-adoption-matrix.py)。矩阵记录每条路径的来源集合、owner、base/ours/tag/current Git blob、当前 SHA256、字节身份分类、语义决定及验证日志。脚本只读 Git，不修改 index。

最终分类为local-exact212、merged-or-adapted438、ours-and-rc1-identical16、rc1-exact74、local-addition1、removed7。它们记录源码身份，不能单独证明功能完整；preview的`exact_bytes`另列。矩阵在最终构建/检查完成后生成，748路径均与[candidate-freeze.final.json](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/candidate-freeze.final.json)逐文件SHA256一致。该冻结含20489源码文件，all-source指纹`680c172444b249a0dfc06370dcfa693af9dfc079ceb2404fbfe20838f00a2fda`；product及成功artifacts输入指纹同为`bc5607dc1ba97f02da3efe790a8732d35ce0b1d7868c16c5c83324528bcdacfb`。

## 3. 本地前端连接新后端的方式

| 用户能力 | 保留的本地表现 | 接入的 rc.1 合同 |
| --- | --- | --- |
| 对话与轨迹、回合折叠 | 本地消息、压缩、代码/终端卡片、普通 process 6px 间距、轨迹入口 | ChatFlow、ChatNode/Group seats、Turn-data、presentation policy、flow motion、steering/accepted echo |
| 模型与 Chat/Work | 本地模型路由、默认偏好、idle 切换与移动端搜索焦点 | Host 权威 AgentModel、retained projection、advisory catalog、preset 选择结果 |
| 输入、展开、编辑重发 | resident composer、本地尺寸和展开布局、idle 编辑 | 新 Store/factory hooks、Lexical 原子命令 chip、accept callback、Host edit/fork admission |
| 文件、@、附件与预览 | 文件管理、64px 缩略图、文件引用、Office/HTML/code/图片预览 | Files byPane/factory/attach/hold、UserText/UserContent factories、message image slots、上传与 native-open outcome |
| 侧栏与移动端 | 本地 dock/float、抽屉和嵌入宽度轴、28px context ring | ready/visibility、浮窗回 dock 展开、session retention、真实 context menu/file drag、视口坐标 |
| 用量、交付与云工具 | 本地计费面板、准确文件路径指导、Executor/BFF | durable billing receipts、唯一 shared file-reference owner、工具作用域内 present 指导、新 Agent 生命周期 |

采用了新合同所需的 DOM/生命周期规则，同时保留本地 36px view-label 间距、26px dock 预留、28px context ring、6px process 间距。新增 viewTabs wrapper 与入口/更多菜单行、标题 clipping/fade、固定 composer z-index 9、margin-top:auto、compositing hint 和关闭 scroll anchoring。静止高对比度色的五处 `:not(:hover)` 不放入 hover 媒体条件；正向 hover 继续限制在支持 hover 的设备。

## 4. 当前验收账本

以下每行是单次日志或明确范围，范围互有重叠，**不可相加为总通过数**。完整结果与尚未完成的项目在 [采用评估](DSH_0.2.2-rc.1_ADOPTION.md) 同步维护。

| 范围 | 已有证据 |
| --- | --- |
| Chat/conversation/model/attachment/deliverables/subagent UI 与 shared guidance | `ui-adoption-focused18.log`：143 files / 2354 passed |
| 输入 acceptance、后续编辑及取消/释放合同 | `ui-adoption-acceptance19.log`：3 files / 71 passed；加强 skeleton 的 accept 前后与迟到 outcome 断言 |
| 模型品牌边界与 workflow 子会话身份/焦点折叠 | `ui-adoption-types21.log`：2 files / 79 passed；保留打开会话及焦点延迟关闭断言 |
| Sidebar 与 schedule | `sidebar-schedule-final.log`：21 files / 357 passed |
| Files | `sidebar-files-aggregate-fixtures-final.log`：23 files / 277 passed |
| Cloud Host fixture | `cloud-host-fixture-final.log`：8 files / 186 passed |
| working-directory initiator与真实skills调用 | `cloud-working-directory-owner-tests-final.log`：3files/41passed；`cloud-loader-skills-owner-final.log`：live→idle cold→resume全部通过，cold无Agent激活且0Executor FS；`cloud-legacy-manager-skills-owner-final.log`：真实旧manager/BFF发送前后skills通过 |
| 主 WebUI 后端、默认 Fetch、create/恢复、编辑/fork、模型目录 | `cloud-main-webui-backend-final.log`：8 files / 313 passed |
| 持久化与本地兼容 | `persistence-local-compatibility-final.log`：8 files / 503 passed |
| Host/Client aggregate 与完整 artifacts | `build-artifacts.skills-owner-final.log`：8/8 PASS、71.73s、376client artifacts/4public values；随后`build-check.skills-owner-final.log`：Host/Client2/2 PASS、82.69s；冻结前后源码无漂移 |
| 新Client、同源 iframe 与本地能力 | `ui-browser-iframe26.log`：Chromium149单例1/1通过，含cold history/fork/rebind/reload、模式/指定模型Host oracle、编辑修改/取消、Files预览、@chip恢复和1680/390几何 |
| 归档旧Client与候选BFF/Loader兼容 | `ui-legacy-browser29/acceptance-summary.json`：真实旧HTML/6类实际旧资产hash相等；同document断线重连保留text/inline draft/File，真实edit→fork→原地rebind，再普通图片+文本发送accepted且显示完成回复 |
| 浏览器发送的独立持久化核对 | `ui-legacy-browser29/durable-receipt.json`：native v4 seededFork、编辑及普通user/message、76byte PNG对象字节与浏览器原File一致、assistant/message及completed turn/end均落盘；untouched cold未激活 |
| 用量入口实际新Slot接线 | `ui-turn-usage-slot31.log`：3files/169passed，保留详细模式/结算展示与receipt reasoning来源；完整标准会话测试props通过 |
| 主WebUI前端与双语文档 | `ui-main-preferences-and-socket28.log`：主前端5files/92passed，含真实setupSocket回调的延迟版本/查询失败/恢复门控；7真实Svelte编译；17组UI README pairs一致，425 Summary及372模型体验结构均通过 |
| 独立5173主WebUI前端产物 | `ui-main-webui-build32-result.json`：隔离SATA输入、Node22.23.4构建exit0，真实身份`0.9.0-20261110-dsh-rc1-stage`；4677新文件与1061现役immutable URL核hash后union，保留482旧专属文件且全部新产物未变；主共享build未改 |
| 主树转入、元数据与overlay | `source-transfer.apply-final.log`：20489路径已转入；`metadata-all.check-final.log`及`metadata-overlay.verify-final.log`通过，真实rc.1 overlay SHA256为`8449ea87fe57d61318abbcfffcf516b470d03bb28a9905e86546e66389f0e7e6` |
| 独立stage镜像与隔离运行 | 三镜像同tag `0.9.0-20261110-dsh-rc1-stage`，最终image ID/StartedAt及生产五容器身份以`staging-final.receipt.json`为准；`staging-runtime.receipt.json`核对stage Executor隔离目录与4GiB XFS project硬配额 |
| 独立stage真实主壳只读浏览器 | `ui-staging-browser32/acceptance-summary.json`及`https-runtime-final.json`：实际HTTPS5174登录、新草稿成功create、真实输入框编辑/清空、模型目录和Chat/Work菜单、390px聊天/设置布局、市场Search、后台Tools/Search及Web_tool只读1.00通过；无付费发送、无偏好修改 |
| 实际HTTPS运行链 | `cloud-stage-runtime-final-receipt.json`：create及自动初始选模成功、授权catalog可用、HTML/live access投影逐值一致且owner:false；同一mux五条流保持打开，无推理 |

主前端重连恢复不等待版本查询；build变化仅提示更新，同wire保留SPA导航，明确不兼容才阻止导航。显式刷新保持可用。Svelte兼容身份由 `APP_SVELTE_COMPAT_VERSION` 配置，默认值与现役容器 `/_app/version.json` 的 `0.9.0-20261110-web-prompt-054830` 一致，真实build hash独立发布。兼容窗口保持该token；旧页失活或下一次不兼容发布已有草稿迁移方案后才更换。

旧Worker四份实际static graph各262URL已核hash归档。browser29使用归档旧HTML的embedded模式，在顶层页面加最小同源宿主消息接缝，连接真实BFF HTTP/WebSocket proxy与rc.1 Loader；未重新加载document，重连、编辑后的新child binding及普通图片发送通过。它固定本地auth/context，隔离AgentRun数据库/账务/binding，外部provider使用offline adapter。完整OpenWebUI壳的独立stage验收另记于下段；真实模型推理、账户结算、生产部署切换及真实iPhone未验。本轮保持生产不变。

browser29暴露的`skills/list`错误确认为工作目录模块遗漏initiator的真实产品问题。修复在serialize队列内以调用者提供的Agent建立initiator；41项定向测试及新产物live→idle cold→resume、真实旧manager/BFF发送前后skills核对全部通过。cold读取未激活Agent、未保留live Session且0Executor FS，原技能warning消失。旧manager额外核对冷V3迁移、两次offline turn、assistant edit和续发，untouched会话无V4及激活。

独立stage入口为 **[https://10.201.2.89:5174](https://10.201.2.89:5174)**，客户端须信任既有WanglabAI Root CA。干净Chromium149正常导入公钥CA后，以真实IP访问并通过TLS校验；`isSecureContext=true`、`crypto.randomUUID`为function、`crypto.subtle`可用。没有忽略证书或不安全上下文参数。HTTP5173的真实IP访问不提供安全上下文，已实际触发`crypto.randomUUID`缺失，不能用它作为聊天入口。

真实HTTPS初次初始化的`model-unavailable`及mux 1008/`session is not bound to this chat`已修复，初始失败保留在`ui-staging-browser32/https-runtime-initial.json`。运行链补齐rc.1 credential目录契约和当前chat范围的HTML/live access投影，`remoteAccess/follow`保持待机生命周期。最终真实浏览器使用全新`draft-4043fbb4e6c54f88a7956da89684a776`、新session `8d5ff6eb-0a0e-58e3-95de-8a4ece15945d`通过create，composer可聚焦、编辑及清空；模型目录和Chat/Work菜单可浏览，未切换偏好。同一mux五首帧齐全，正常空闲观察72秒无重新开关mux，console/pageerror/requestfailed及HTTP错误均0；390px聊天主文档和iframe均无横向溢出。最终证据为[https-runtime-final.json](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-staging-browser32/https-runtime-final.json)和[https-diagnostic-final.json](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-staging-browser32/https-diagnostic-final.json)。独立入口已ready；空对话未产生历史/轨迹内容，历史行为由iframe26/browser29另证，真实付费推理与结算未验。设置/模型管理、市场及后台只读通过，未点击Save或更改默认模型/模式。

## 5. 下次升级到 0.2.3 等目标的操作顺序

1. **固定真实目标。** 在只读上游仓库解析 `refs/tags/<tag>^{commit}`，记录完整提交；同时冻结当前本地树、overlay 和 index 指纹。比较对象固定为旧上游 base、本地 frozen ours、新 tag theirs，不能混入 tag 后 master。
2. **在隔离候选做完整三方迁移。** 先审计 `dry-run` 的真实冲突；按 owner 整合 source、依赖和配置。为保留本地功能而适配新合同，迁移所有真实消费者；不能给生产入口添旧别名或 no-op 默认，也不能只覆盖前端或只改版本号。
3. **形成同一矩阵。** 记录冲突、本地保留路径、额外语义修正、preview 来源与当前哈希。文件数、相同行比例和包数量只作导航；行为采用由 API/生命周期和 assembled 证据决定。
4. **生成并检查。** 锁文件、schema/config、persistence acknowledgement、Cordis catalog、tool catalogs、type-equiv/中英文档需在同一冻结输入上产生。每种生成目录指定唯一 owner，避免多个任务交错覆盖。
5. **先合同测试，再实际组合。** 运行受影响测试、旧 Session 格式/持久化回放、取消和 edit/fork、模型路由/计费、云端 FS/附件、Files/侧栏、键盘/触屏与同源 iframe。回放使用 keyless mock/replay；明确新增录制与 intentional refresh 的原因，不用 refresh 隐藏未诊断失败。
6. **冻结后统一构建。** 按仓库的 `build:artifacts` → `build:check` 顺序运行；真实浏览器使用新产物。冻结后重算矩阵并保存源码/产物指纹，任何源改动都要重做受影响的构建与验收。
7. **最后做版本转入与发布。** 审阅可运行候选后，在获准的发布步骤一次收敛正式源码、目标 commit/version、兼容清单与 overlay，然后 `check`/`verify`。Worker 和 Executor 使用同一发布批次中相互匹配的 bundled-skills；二者镜像和内核版本独立记录。检查存量 Executor 换镜像路径，以及已打开旧 Client 遇到新 projection wire 合同后的升级、草稿和编辑恢复，再发布及回滚验证。

同步工具的真实入口位于 [sync-wangh-upstreams.py](/home/wanglab/member/WanglabAI/wangh/deploy/sync-wangh-upstreams.py)。在主仓库根目录可做只读预检：

```bash
python3 wangh/deploy/sync-wangh-upstreams.py check --source dsh
python3 wangh/deploy/sync-wangh-upstreams.py verify --source dsh --offline
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh --offline --ref <真实目标提交>
```

工具支持 `check / verify / dry-run / record / update`，以及 `--source / --ref / --cache-dir / --offline / --yes`。`record` 只能记录 manifest 当前锁定提交上的 overlay，不能替换源码或将旧树升级为新基线。`update --ref <commit> --yes` 才会写 source 与 manifest；必须在隔离发布副本先确认结果与已验收候选一致，存在未处理冲突时继续三方解决。不能在旧树上先改 manifest 再 `record`，那只会把旧实现包装成新版本。

## 6. 归档与未发布事项

旧报告原件为 artifacts 下 `historical-before-full-rc1-DSH_0.2.2-rc.1_SYNC.md` 和 `historical-before-full-rc1-DSH_0.2.2-rc.1_ADOPTION.md`，其 fcc0ad46 历史扫描和选择性回移结论不延用为当前候选结论。保留正常上游文档、license、审计与历史验证证据；只清理已确认重复的临时生成报告。

冻结候选DSH的20489路径已转入主`wangh/dsh`，正式metadata/overlay核对通过；主WebUI、runtime、bundled-skills和Dockerfile已有本轮修改，独立stage三镜像已构建运行。未commit/push或生产部署，未执行付费真实模型请求。最终构建、748矩阵及独立HTTPS测试入口的真实浏览器验收已完成；生产切换尚未执行。
