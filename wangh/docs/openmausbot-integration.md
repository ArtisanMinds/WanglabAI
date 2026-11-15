# OpenMausBot 助手与浏览器接入调研

日期：2026-11-16。范围：本地 `subproject/OpenMausBot/` 的实际代码，以及 WanglabAI 的 OpenWebUI–DSH–Terminal 集成。本文是接入建议，尚未安装或启用新的浏览器服务。

用户已授权直接使用、复用、修改和本地化 OpenMausBot，授权已写入根目录 AGENTS.md。

## 建议

保留现有独立工作区。先做可保存的助手配置和服务器浏览器，再接用户自己的 Chrome／电脑。无需部署另一套完整 OpenMausBot，也不需要购买额外云电脑服务。

| 用户功能 | 我们已经有的部分 | 值得复用的部分 | 实际接入位置 |
| --- | --- | --- | --- |
| 我的助手：名称、指令、模型、技能、默认工作区 | DSH preset／自定义模式、模型绑定、技能、用户记忆 | OpenMausBot 的助手配置与启停交互 | OpenWebUI 管理配置，DSH 执行，沿用现有对话／轨迹 |
| 浏览器：打开、点击、输入、查看页面 | Terminal 镜像已包含 Chromium，DSH 有 browser-use 注册接口 | 浏览器会话、页面流、人工接管、下载映射 | 浏览器在用户的 Terminal 中按需启动，DSH 注册操作工具，前端复用侧栏 |
| 保存网页登录状态 | 已有用户隔离和持久目录 | profile 生命周期、同 profile 排队、空闲释放 | profile 按用户／助手隔离，空闲关闭进程而保留 profile |
| 连接我的 Chrome | 尚无面向用户的设备配对功能 | device link、Chrome lending 与 CDP 转发 | 用户电脑运行连接端并主动连服务器；前端显示在线、连接、断开 |
| 操作用户电脑桌面 | 现有 Terminal 是服务器执行环境 | 本地电脑 MCP bridge 和设备授权 | 后续单独增加连接端；浏览器连接本身不等于桌面控制 |
| 定时助手 | DSH 有 schedule 模块，但生产禁用了独立调度界面 | 任务编辑、暂停、下一次执行、运行结果展示 | 在现有后台调度中补用户身份与计费；不依赖浏览器页面常驻 |

## 浏览器落地方式

首选复用每个用户现有 Terminal 容器，在需要时启动浏览器进程。我们的 runtime 已设置 Chromium 路径和网络代理策略。前端只负责显示网页画面、鼠标键盘、接管／继续；模型仍由 DSH 调度，使用同一条对话和用量记录。

如果后续需要独立浏览器资源限额或更完整的图形桌面，再把浏览器进程移到按需启动的配套容器。不能因为已有浏览器功能就为每个助手长期新开一套工作区。浏览器空闲关闭必须独立于文件／终端页签的切换，否则会重现切页重连；关闭浏览器进程后再允许 Terminal 正常空闲回收。

服务器性能不决定是否需要新架构。主要负载来自同时打开的浏览器和页面，助手配置本身很轻。上线前应测实际网页的启动耗时、并发内存和画面传输；本次没有运行浏览器负载测试，不能给出已验证的并发人数。

## 用户自己的浏览器

当前源码已经有真实实现，不能只按较早的 `computer-use-integration.md` 中 “Later: extension bridge” 判断：

- `server/device-links.ts`：按用户和设备维护连接，区分网络转发与 Chrome，支持断开和在线状态。
- `server/browser/lent-chrome.ts`：为浏览器会话提供本地 CDP 入口，经过用户设备连接访问真实 Chrome，空闲时断开。
- `electron/device-chrome.mjs`：在用户电脑读取 Chrome 的 DevTools 连接信息，通过本机连接转发。
- `docs/superpowers/specs/2026-10-26-cloud-my-chrome-design.md`：说明已经实现的 My Cloud → 个人 Chrome 路径及边界。

因此，用户可以使用自己已登录的浏览器，但需要本地连接端和 Chrome 的连接许可；仅打开我们的网页不能直接控制电脑上任意浏览器。原项目将这条通路限定于个人 My Cloud，不能原样当作多人 SaaS 功能：需把设备登记、会话持有者、注销断连适配为我们的用户身份。电脑离线时应明确显示离线，不能悄悄换到没有该登录状态的服务器浏览器。

## 可复用代码与取舍

| 本地源码 | 复用价值 | 接入判断 |
| --- | --- | --- |
| `subproject/OpenMausBot/server/browser-runtime.ts`、`browser-engine.ts` | 当前默认 agent-browser 路径与生命周期 | 优先研究这一条稳定默认路径 |
| `subproject/OpenMausBot/server/browser/service.ts`、`browser/viewers/` | profile、页面画面、接管和资源关闭 | 抽取适配，保留我们的侧栏与设计组件 |
| `subproject/OpenMausBot/server/browser/config.ts`、`browser/engines.ts` | 可选自有 Chrome 驱动、并发和 idle 配置 | 源码标记为 early test，暂不作为首发默认 |
| `subproject/OpenMausBot/server/device-links.ts`、`browser/lent-chrome.ts`、`electron/device-chrome.mjs` | 用户自己的浏览器连接 | 第二阶段；复用协议，适配多用户身份 |
| `subproject/OpenMausBot/server/local-computer-proxy.ts` | 本地电脑操作 MCP bridge | 后续桌面控制，不与浏览器功能混为一谈 |
| `subproject/OpenMausBot/server/routine-schedules.ts`、`docs/routine-schedules.md` | 定时任务规则和运行状态 | 复用产品交互；执行仍归 DSH，避免两个调度器同时跑 |
| `wangh/dsh/packages/browser-use/browser-use/` | 浏览器 provider 注册 | 只是注册服务，并不等于浏览器操作已经接通 |
| `wangh/open-terminal/Dockerfile`、`wangh/deploy/production/Dockerfile.runtime` | 已有 Chromium、执行隔离与网络配置 | 直接沿用 |
| `wangh/runtime/wanglab.patch.yml` | 用户自定义模式、生产调度界面开关 | 与现有产品整合，不覆盖 Chat／Work 和对话展示 |

## 推荐实施顺序

1. 我的助手：复用当前模式／技能配置，允许保存、选择和修改助手；配置与对话都归用户所有。
2. 服务器浏览器：完成一条“打开网页 → 模型操作 → 用户接管登录 → 模型继续 → 下载到当前工作区”的链路，并按既有规则空闲关闭。
3. 我的 Chrome：增加设备连接端、配对、在线状态和断开功能。
4. 定时助手与本地桌面控制：分别适配用户身份、后台唤醒和执行记录，再开放。
