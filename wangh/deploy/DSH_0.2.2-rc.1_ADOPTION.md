# DSH 0.2.2-rc.1 采用矩阵与验收证据

更新日期：2026-11-10。隔离候选采用真实 rc.1 的后端与运行合同，并保留 Wanglab 本地前端及云端集成。目标为 `66491b05e3f05ad35bcdd4f6cd7ed26041d9e3db`，base 为 `5badb15009ae1756c3afe0ae0cef1faafc290ccc`，冻结本地 ours 为 `b77073675405ea94259ee6e8bd1e6f185280eb2a`；`fcc0ad46` 是 tag 后 master，不是 rc.1。

冻结候选位于 `/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/dsh`，20489源码路径已真实转入主`wangh/dsh`；metadata已锁真实rc.1，overlay replay及全部source check通过。主生产仍为`054830`，未做生产部署。主树已采用新Agent/ChatFlow/Store/Factory合同；旧报告的“没有迁Agent、没有ChatFlow、仅挑选回移”结论已被取代。版本状态与未来升级步骤由[同步手册](DSH_0.2.2-rc.1_SYNC.md)维护。

## 1. 源码身份与矩阵解释

证据根目录为 `/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts`。逐路径 [JSON](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-adoption-final-matrix.json) 与 [TSV](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-adoption-final-matrix.tsv) 包含421个本地UI路径、263个UI冲突、全部491冲突、28个runtime合同重整、hover/preview及额外语义修正的最终并集748路径。最后的工作目录initiator源码、两份测试与README pair均已纳入。

最终分类为local-exact212、merged-or-adapted438、ours-and-rc1-identical16、rc1-exact74、local-addition1、removed7。矩阵逐文件Git blob与SHA256在最终构建/检查后重算，均匹配[candidate-freeze.final.json](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/candidate-freeze.final.json)。冻结的20489源码文件all-source指纹为`680c172444b249a0dfc06370dcfa693af9dfc079ceb2404fbfe20838f00a2fda`；product及成功artifacts输入指纹均为`bc5607dc1ba97f02da3efe790a8732d35ce0b1d7868c16c5c83324528bcdacfb`，最后验证期间无源码漂移。

矩阵按文件记录字节身份与语义决定。`local-exact` 证明本地字节保留，`rc1-exact` 证明真 tag 字节采用，`merged-or-adapted` 指合并或适配；均不等于独立行为证明。preview仅记录来源与 `exact_bytes`，不据“有预览”宣称整份采用。验证范围以本报告的单次日志为准，重叠套件不相加。

## 2. 保留本地前端、采用 rc.1 合同

本轮主 WebUI 的 1.1–1.7 逐项验收对应如下。主 WebUI 修改与隔离 DSH 候选分别验证，静态核对不代表已完成浏览器或生产验收。

| 用户要求 | 实际采用与复用位置 | 当前证据 |
| --- | --- | --- |
| 1.1 市场信息 Search 双语同名 | ModelPrices 的市场信息项使用 Search，中文和英文一致 | 主 WebUI源码及双语静态核对；真实HTTPS5174 Chromium市场Model information中Search及web_search/web_fetch价格可见 |
| 1.2 Chat 抓取可取消、新对话默认选中，Work 必选 | 共用 mode capability 与 web-tool default 投影；Chat 保留用户关闭，Work 强制启用 Fetch | `cloud-mode-fetch-tests.log`：79 passed；`cloud-main-webui-backend-final.log`：313 passed，范围重叠不相加 |
| 1.3 外部连接 Tools 下的 Search | 保留 Tools 父级，在其下将 WebToolsConnection 子项命名为 Search，统一搜索/网页读取连接文案 | 真实HTTPS后台Connections可见Tools父级及Search子项；`https-admin-connections.png` |
| 1.4 删除 Cache Base Model List 全链功能 | 移除设置 UI、API、配置和 startup 分支；保留正常模型目录缓存及失效机制 | 主backend/src/runtime定向检索无旧配置/state/UI名；真实HTTPS Connections无该项；目录缓存包含在后端313项内 |
| 1.5 Web_tool 倍率显示1.00 | Web_tool只读倍率显示统一为1.00，复用现有倍率行样式，保留与NewAPI一致的工具计费语义 | 真实HTTPS后台Multipliers：Web_tool行0个input、1个output，值1.00；`https-admin-web-tool-multiplier.png` |
| 1.6 复用与去重 | shared file-reference 唯一 owner；UI 只在可达 present scope 注册指导；provider/目录缓存沿用已有函数；本地复制、导航与 Files 保持单一入口 | guidance 的 focused18/acceptance19；provider/cache 从实际 diff 核对，未另造平行函数 |
| 1.7 技能 market 同步 | bundled-skills 与 market 来源、版本、hash/license 一致性；Worker/Executor 同批次匹配发布 | integrity JSON 全部核对；Drama 自检7组exit0；render 4 passed/2 skipped，尚未 GUI 验收 |

| 范围 | 本地用户能力 | 新合同与最终决定 | 验证范围 |
| --- | --- | --- | --- |
| Chat/轨迹 | 本地消息外观、终端/代码卡片、压缩、轨迹入口、阅读位置 | 真 ChatFlow/ChatNode/Group/Factory、Turn-data、presentation policy、flow motion 与 steering tail；保留6px普通process间距 | focused18含ChatView、分支尾、折叠/手动展开、分页/计时、reasoning、turn-tail spacing；iframe26历史/fork及browser29发送另验，stage空对话未生成轨迹内容 |
| 回合状态与计时 | 回复计时、历史导航后持续、结束稳定 | 权威 Turn start 无可见导航 anchor 时仍提供时钟；Session停止而Turn仍open时隐藏保留seat，持久turn/end后移除 | focused18保留时钟与holding两个阶段断言；真实stage未发送推理，不扩张为实时回合计时验收 |
| 模型与模式 | 本地默认模型、provider/route、Chat/Work和idle切换、手机不自动聚焦搜索 | Host权威AgentModel、retained projection、advisory目录、新label slot与preset选择结果 | focused18；main后端313项；iframe26：Chat/Work idle 双向切换、指定模型及 Host projection oracle 通过 |
| 输入与编辑 | 常驻输入、展开、命令、引用、编辑重发、idle可用 | 新Store/factory/hooks；命令是独立atomic chip，参数是真实文本节点；Host accepted前不清草稿，accept后清且晚outcome不覆盖后续编辑 | focused18；acceptance19额外71项含取消/释放；编辑/fork在后端313项内；iframe26编辑修改/取消；browser29真实旧Client重连保留草稿后编辑提交、fork/rebind及普通发送通过 |
| 文件/@/附件 | 本地文件管理、上传/批量/回收站、@引用、64px附件与原图 | Files byPane/factory/attach/hold，旧owner晚写拒绝，session retention；UserText/UserContent factories、message image slot、上传状态 | Files 23files/277；focused18附件/输入；iframe26 Files真预览、@chip重载；browser29保留同File跨重连/rebind并发送有效PNG，独立落盘字节核对一致 |
| 预览与交付 | 图片/Office/HTML/code预览、准确绝对路径和相对cwd、成功写后声明保存 | shared file-reference唯一owner；UI只在当前scope可达present时提供卡片指导；native-open返回真实outcome | focused18含shared作用域/卸载/route与卡片；17 named UI README pairs consistent（含deliverables） |
| 侧栏/dock/float | 本地宽度轴、嵌入/移动抽屉、浮窗和文件树 | 新ready/visibility/lifetime、context menu/file drag；浮窗回dock按上游合同展开，显式collapse另验aria-hidden | sidebar/schedule21files/357；Files277；iframe26桌面剩余主栏/段落逐行/输入框几何通过，390px自动全屏通过 |
| 定时任务 | 本地名称优先布局、频率控件、记录与会话入口 | tabs→editable name→nextRun→instruction；afterName slot保留新target/project/timing编辑；等待Host ack后关闭 | sidebar/schedule357内；不回滚新返回值/权限合同 |
| 用量/结算 | 本地pill、成本分解、token/用量面板 | durable projection与真实billing receipts；普通clipped reading恢复rc.1 tooltip，成本详情tooltip保留 | focused18 stats/usage；cloud Host186；turnUsage实际slot接线3files/169passed |
| 云工具与会话 | WebUI同源iframe、Executor FS/终端/浏览器出口、授权模型和账户结算 | 新async Agent生命周期、FactoryOwnership、retained projection、Session edit/fork与Host默认Fetch；保留BFF/Executor权威 | cloud Host186、主后端313、持久化503；browser29真实BFF proxy/rc.1 Loader、历史/fork/prompt通过；真实HTTPS主壳新草稿create、目录及五条流通过，真实推理/账户结算未验 |

输入旧用例中的“`/goal 立即发布` 被截成 `/goal 立即`”已定位为测试先用 `setDraft` 替换整份语义文档、清掉chip，再覆盖唯一TextNode的旧假设。现用真实Lexical编辑保留chip，原生同步只改其后参数节点，仍严格断言完整“立即发布”；6个命令名的删除参数/分隔符场景亦保留claim断言。没有把截断后的文本改成新预期。

## 3. 样式与结构的具体采用

| 位置 | 保留的本地选择 | 采用的必要规则 |
| --- | --- | --- |
| ChatView / ChatGroupSeat | 普通process gap均6px、压缩样式、正向hover gate | Flow slot ancestry、空Seat零间距、turnSpacer、fold/motion/reduced-motion、holding status、steering/text-interaction、横向clip |
| ConversationRoot | 共享宽度轴、36px view-label节奏、本地嵌入布局 | 新viewTabs实际wrapper；entry/menu行gap16px20px；标题clip/fade；窄Web去多余inset；固定composer z9、margin-auto、will-change、overflow-anchor:none |
| InputBar / ContextMeter | 26px dock预留、4px顶部padding、28px ring和展开高度 | 新resident composer与上传/引用/chip合同；空hero dock隐藏；菜单/浮层遵循portal与可见视口 |
| Files / dockkit / right sidebar | 本地文件管理和panel外观 | byPane/factory/handle owner、ready、float/dock、visibility和focus生命周期 |
| touch hover | 五处静止高对比色：ContextMeter、InputBar、dockkit两处、ExpandButton | 静止 `:not(:hover)` 规则在媒体条件外；正向hover受hover能力条件限制，不能连静止态一起禁用 |

样式测试中保留本地26px/28px/36px的明确断言；没有机械使用上游文本pill或32px间距替换外观。新增的wrapper、席位和overflow规则服务新DOM与生命周期；真实 Chromium iframe26 已验桌面侧栏展开后主栏、普通段落逐行和输入框界限；其他几何场景不由该单例推定。

## 4. 云服务边界与另行评估的产品

| 内容 | 当前能力与决定 |
| --- | --- |
| 本机Desktop/Tauri/Electron、VSCode、托盘、系统安装/升级/文件选择 | 当前云访问链没有这些本机宿主服务，不迁入共享Worker运行链；底层有依赖的包保留 |
| 独立账户、模型设置、插件/技能市场 | WebUI已管理用户、授权模型、结算与技能，overlay关闭重复入口；迁依赖/合同，不新增第二个产品权威 |
| 本地subprocess、FS/attachment/spill provider | 生产经每用户Executor与账户BFF，保留远程路径/隔离，不将工具读写改到共享Worker本机 |
| Agent浏览器 | 已有agent-browser/Chromium和Executor出口；右栏浏览器不等于Agent操作的浏览器。可见会话、画面与接管属另立项能力 |
| 虚拟电脑、远程桌面、CUA | 当前headless浏览器不是完整虚拟电脑；按每用户会话、资源与交互需求单独评估，不能简单称“云端无用” |
| team/forge/worktree/自动化任务板 | 新产品组合，当前无完整入口；保留被preset/依赖引用的包，按需求立项 |
| dsh-message-copy-enhance / message-rail | 本地已有Markdown/公式/表格复制与TurnNavigator，不再装第二套复制拦截或导航状态 |
| dsh-context | context ring/usage与当前功能重叠；Fleet/跨会话活动/趋势属新增能力。估算成本不能替代实际结算 |
| DSH-better-sidebar | 本地已有Files/上传/批量/回收站/对比/编辑/终端；Git graph/side chat另评估，不整包引入第二套panel状态 |
| dsh-web / notification / rewind | 多产品合集、后台通知、对话+文件原子回退各有独立语义；现有编辑/fork不等同原子回退，分别评估 |
| univer-office / smart-charts / dream-skin | 现有文件预览不等同办公编辑器；新编辑/图表按需求评估，主题不重复覆盖宿主和本地token |

Node24/pi-ai1.3/Cordis4.1等是在用核心链的成组升级，已经纳入候选；不能因某些本机产品不适用就把整个新后端留在旧版本。

## 5. 技能同步与发布要求

技能来源与license/hash证据在 [cloud-skills-integrity.json](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/cloud-skills-integrity.json)：Drama `3d813c3` / v0.11.2 / 208files /12stages；Gongwen `6a41282` /v2.15.0 /38mapped、7处明确适配；Video目录`366da94` /459条，Framewright实现仍为`7d3245a`，没有用目录版本替换实现。全部manifest与本地/upstream hash、license核对通过。

`cloud-skills-drama-selftests.log` 的7组自检exit0；`cloud-skills-render.log`为4passed/2skipped，缺少Executor browser/media链的两项未验收，不能写完整render通过。Worker与Executor均须发布相同bundled-skills；存量Executor需经`only_idle` refresh或idle reaper回收后下次访问以新镜像重建，不能仅构建Worker就认定已同步到旧容器。

## 6. 验证与当前限制

| 日志（均位于证据根目录） | 单次结果与范围 |
| --- | --- |
| `ui-adoption-focused18.log` | 143files /2354passed：Chat、conversation、model、attachment、deliverables、subagent UI及shared guidance |
| `ui-adoption-acceptance19.log` | 3files /71passed：输入accept、晚结果、取消与释放；与focused18重叠 |
| `ui-adoption-types21.log` | 2files /79passed：模型品牌边界、workflow 子会话身份/父级约束、打开和焦点延迟关闭；替代types20的7项fixture失败 |
| `ui-readme-pairs27-check.log` | 17组UI中英文README pair一致；六组Summary精简、细节移入正文并补缺译；全语料检查由core统一负责 |
| `ui-summary-check27.log` / `ui-model-experience27.log` | 425个英文Summary均≤100词；372个README模型体验结构均符合 |
| `ui-turn-usage-slot31.log` | 3files/169passed：真实turnUsage slot注册、详细模式、用量/结算面板、隐藏恢复与receipt reasoning来源；完整标准会话测试props通过 |
| `ui-main-preferences-and-surface27.log` | 主前端4files/83passed：原80项加版本延迟/失败与已知不兼容恢复门控 |
| `ui-main-preferences-and-socket28.log` | 主前端5files/92passed；真实setupSocket回调在版本Promise未完成时已恢复连接并发出user-join/heartbeat，查询失败仍恢复，明确不兼容后wire匹配才恢复 |
| `ui-main-svelte-compile-final.json` | 7个实际Svelte组件编译通过，中英translation JSON均可解析 |
| `ui-main-webui-build32.log` / `ui-main-webui-build32-result.json` | SATA独立主前端构建exit0，Node22.23.4，输入4702文件fingerprint `e798d64b2d800573ae362ca77300e52a7340e75453397b611ac502a098415130`；新产物4677文件，1061现役immutable URL逐hash无冲突union，保留482旧专属文件且所有新文件不变 |
| `sidebar-schedule-final.log` | 21files /357passed：right Sidebar与schedule |
| `sidebar-files-aggregate-fixtures-final.log` | 23files /277passed：Files |
| `cloud-host-fixture-final.log` | 8files /186passed：云Host组合fixture |
| `cloud-working-directory-owner-tests-final.log` | 3files/41passed：两项工作目录owner回归、admission及skills可见性期望；保持既有includeRestricted和full-access语义 |
| `cloud-loader-skills-owner-final.log` / `cloud-legacy-manager-skills-owner-final.log` | 新compiled/fresh Loader的live→idle cold→resume skills与initiator恢复全部通过；cold未激活Agent、未保留live Session、0Executor FS。真实b7707367旧manager/BFF发送前后skills、冷V3迁移asOfSeq3、两次offline turn、assistant edit和续发通过；untouched无V4/无激活 |
| `cloud-main-webui-backend-final.log` | 8files /313passed：主后端默认Fetch、create/恢复、编辑/fork、模型目录及缓存失效 |
| `persistence-local-compatibility-final.log` | 8files /503passed：持久化与本地兼容 |
| `core-snapshot-replay.final.log` / `core-snapshot-replay.remaining-final.log` | 两批各7passed/177skipped：第二批覆盖both-mode-turn、mcp-resources-ptc、ptc-node-read-only、workspace、ptc-python-turn、ptc-read-image、ptc-turn，范围不累加 |
| `core-explicit-reasoning-refresh.log` / `core-explicit-reasoning-replay-final.log` | 显式CLI refresh后由独立oracle核对，再普通replay：1passed/183skipped |
| `build-artifacts.skills-owner-final.log` / `build-check.skills-owner-final.log` | 最终artifacts8/8 PASS、71.73s，376client artifacts/4public values；随后Host/Client aggregate2/2 PASS、82.69s，freeze记录成功输入与当前product指纹相等、无源码漂移 |
| `ui-browser-iframe26.log` / `ui-browser-iframe26/geometry.json` | Chromium149单例1/1通过：同源iframe cold history→fork→rebind→reload、Chat/Work idle、指定模型+Host oracle、编辑修改/取消、File预览、@chip重载，1680/390px截图和几何 |
| `ui-legacy-browser29/acceptance-summary.json` | Chromium149真实旧HTML/旧资产连接候选BFF/Loader：同document断线重连保text/inline draft/File，编辑真实fork/rebind后普通图片+文本发送accepted、完成回复可见 |
| `ui-legacy-browser29/durable-receipt.json` / `ui-legacy-durable-oracle.py` | 独立oracle exit0：v4 seededFork、编辑user/message seq17、普通user/message seq30及requestId、2×2/76bytes PNG的实际对象字节、assistant/message与completed turn/end均核对；untouched cold未激活 |
| `metadata-all.check-final.log` / `metadata-overlay.verify-final.log` | 全部source check和真实rc.1 overlay replay通过；DSH overlay SHA256为`8449ea87fe57d61318abbcfffcf516b470d03bb28a9905e86546e66389f0e7e6` |
| `image-worker.staging.log` / `image-executor.staging.log` / `image-webui.staging.log` | 三镜像同tag `0.9.0-20261110-dsh-rc1-stage`；最终image ID/StartedAt及生产五容器身份以`staging-final.receipt.json`为准；Worker运行Node24.12.0/DSH0.2.2-rc.1 |
| `staging-runtime.receipt.json` | 生产镜像与启动前一致；stage Executor独立网络/目录/cgroup，4GiB XFS project硬配额及隔离工作区读写probe通过，推理请求0 |
| `ui-staging-browser32/acceptance-summary.json` / `https-runtime-final.json` | 实际HTTPS5174真实登录、全新草稿create、composer聚焦/编辑/清空、模型目录和Chat/Work菜单、390px聊天/设置布局、市场Search、后台Tools/Search、移除缓存项和Web_tool只读1.00通过；无付费发送、无默认模型/模式修改 |
| `cloud-stage-runtime-final-receipt.json` | 实际HTTPS create和自动初始选模成功、授权catalog可用；HTML/live access逐值相等、owner:false且只授权当前session；同一mux五条流打开，无推理 |

主前端使用显式 `X-Wanglab-Client-Build` 获取真实发布身份；build变化只复用更新提示。已知兼容或尚未确认的页面在socket连接时立即恢复，版本查询后台执行；只有显式不同的 `dsh_wire_version` 阻止SPA导航。刷新仍由用户主动触发。Svelte的兼容身份由 `APP_SVELTE_COMPAT_VERSION` 独立配置，当前回退值 `0.9.0-20261110-web-prompt-054830` 已由core读取现役容器 `/app/build/_app/version.json` 核实；真实 `webui-build.json` 和API build hash不被伪装。兼容窗口内保留此token，只有旧页失活或不兼容升级已有草稿迁移方案时才更换。

iframe26等待侧栏过渡完成并核对主栏/侧栏边界及普通段落逐行oracle，桌面几何通过；390px是Chromium CSS视口，不是实际iPhone。scaffold缺少真实WangH billing endpoint，存在404警告，没有真实账户结算浏览器证明。

browser29实际下载6类旧资产，全部HTTP200且SHA256逐项等于现役Worker归档；旧HTML的embedded模式运行在顶层页面，附最小同源宿主消息接缝，未装入完整OpenWebUI壳。真实BFF `_proxy_http` / `_proxy_websocket` 连接rc.1 Loader，浏览器不reload document，断线后收到新snapshot并保留text/inline draft与同一File对象。实际`_wangh/edit`执行原生fork、模型选择和prompt，新child binding原地生效；File跨owner保留，blob URL按owner重建并回收旧URL。有效PNG和文本普通发送后composer清空、完成回复可见，持久化oracle另核对实际附件字节与日志。

该浏览器组合固定本地auth/context，AgentRun数据库、账务及binding使用隔离接缝，外部provider使用offline adapter，没有付费调用。它验证归档旧Client与新BFF/Loader兼容；完整主WebUI登录/设置由下方独立stage另验，真实推理、账户结算、生产切换和手机硬件未验，生产保持不变。

browser29暴露的`skills/list`错误属于工作目录模块遗漏initiator的真实产品问题。`packages/session/working-directory/src/index.ts`在serialize队列内以调用者提供的Agent建立initiator，避免队列切换后丢失fs执行owner。41项定向测试和新compiled/fresh Loader的live→idle cold→resume、旧manager/BFF发送前后skills全部通过；cold无Agent激活、无live Session保留且0Executor FS，原技能warning消失。该缺陷已修复，不归为fixture限制。

独立stage实际入口为 **[https://10.201.2.89:5174](https://10.201.2.89:5174)**，客户端须信任既有WanglabAI Root CA。Chromium149正常导入公钥证书后，以真实IP访问通过TLS校验，`isSecureContext=true`、`crypto.randomUUID`为function且`crypto.subtle`可用；未使用忽略证书或不安全上下文参数。HTTP5173已实际触发`crypto.randomUUID`缺失，不能作为聊天入口。设置和市场检查均未修改偏好，后台未点击Save；390px设置文档宽度为390，无横向溢出。

真实HTTPS初次出现的`model-unavailable`及mux 1008/`session is not bound to this chat`已修复，初始失败证据仍保留在`ui-staging-browser32/https-runtime-initial.json`。运行链补齐rc.1 credential目录契约和当前chat范围的HTML/live access投影，`remoteAccess/follow`保持待机生命周期。最终真实浏览器清除的仅是本测试tab的旧home-draft标识，生成全新`draft-4043fbb4e6c54f88a7956da89684a776`及session `8d5ff6eb-0a0e-58e3-95de-8a4ece15945d`，create result.ok=true；输入框可聚焦/编辑，未发送文字时Send可用，清空后恢复disabled。模型目录含gpt-6.1-sol及其他授权选项，Chat/Work菜单可浏览，未实际切换。同mux五首帧齐全，正常空闲观察72秒无重新开关mux，console/pageerror/requestfailed及HTTP错误均0；390px聊天主文档及iframe宽度均390，无横向溢出。最终[运行receipt](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-staging-browser32/https-runtime-final.json)与[诊断](/home/SATA/WanglabAI/operations/dsh-rc1-migration-20261110-kxbsi__z/artifacts/ui-staging-browser32/https-diagnostic-final.json)支持独立入口ready。空对话未生成历史/轨迹内容，相关行为由iframe26/browser29另证；未做付费推理和结算，也未做真实iPhone/Safari硬件验收。

阶段focused12–17与早期构建失败日志均保留，用于追溯修复；结果按最新对应范围判断。矩阵收录日志不等于其每条记录已单独行为验证。jsdom的DOM/视口模拟不等于真实Safari/iPhone键盘测试，Chromium触屏模拟也需如实限定设备范围。

冻结候选DSH的20489路径已转入主`wangh/dsh`，正式metadata/overlay核对通过；主WebUI、runtime、bundled-skills和Dockerfile已有本轮修改，独立stage三镜像已构建运行。未commit/push或生产部署，未执行付费真实模型调用。最终构建、748矩阵、归档旧Client的重连/草稿/编辑恢复和发送兼容、独立HTTPS主界面新草稿及只读验收已完成；生产切换未执行。
