# 0.7.3 上游同步记录

## 2026-09-30 补充核对

已用 `git ls-remote origin HEAD` 核对以下仓库，工作副本与远端 HEAD 一致：DSH `639ed015397290b3745d163aafe02ffee4aa3f84`、Pi `1b347794e2a630e4359f2584f4eea388145d0ddf`、OpenCode `2fa3363c924c5c3e367b84a87ae478296a0ed59b`、Open Terminal `b58442aa8599755525878f917b621e0145b0e8f7`、OpenWebUI `8bd8b4fac5e059578ac0c74b3c18d11139f88b7d`、Better Sidebar `492661a3ea304ad151611de70e7412494be234da`、Smart Charts `0595787f346e53c81d617ce3f86888ebbd58b5d8`、DEEIX-Chat `33056c7e67e8d6625183f88a1a9e8206e714bd88`。

- 已采用：Pi `12c416e1a6f4c673523c04aebc30827266485684` 的 GPT-6.1 Sol 模型身份、模态及五档思考能力，复用本地原生 Responses 目录补充机制；不整包升级 Pi。官方模型页确认完整上下文 1,050,000、输出 128,000，管理员已有 256,000/220,000 容量与压缩阈值仍优先。
- 价格：本地 New API `/api/pricing` 返回 `gpt-6.1-sol` 的 `model_ratio=1`、`completion_ratio=5`，展示原价输入 2、输出 10。其缓存读写倍率为 0.1、1.5，与官方价格不同；继续使用 New API 回执结算，不覆盖为官方值。非绘图加收及积分扣减由现有回执结算路径负责。
- 优先候选：DSH `6a0f36cdea` 的长对话渲染稳定引用与快捷键弹窗查询缓存、`3ec8cd925d` 的模型菜单 IntersectionObserver、`f0e97fb7bc`/`10a4a17ccc` 的 Client inspect 超时和离线跳过。前两项涉及本地尚未采用的 factory、shortcuts、MenuGroup 架构，需按现有组件逐项迁移；诊断修复涉及请求生命周期和错误返回，需单独回放验证。此次只核查，不将候选标记为完成。
- Pi 0.99.0 的 Responses 未完成工具调用保护值得单独回迁；0.99 同时更改图像模型 API 与生成目录格式，不宜为新增一个文本模型整包升级。
- Open Terminal、OpenWebUI 没有新的远端变化。Better Sidebar 新提交仅 README；Smart Charts 8.4.1 仅将 DSH peer 依赖升级至 0.2.0-rc.2，本地仍使用 8.4.0 功能与固定依赖。
- DEEIX-Chat 本轮主要为桌面端下载、Windows 安装及目录重构，不直接引入现有 Docker Web 部署。

协议依据：OpenAI `https://developers.openai.com/api/docs/models/gpt-6.1-sol.md` 与 Pi 模型生成器。官方 `none`、`minimal` 均不支持；工具调用走 Responses。原生压缩继续由现有路由能力决定，使用所选模型。

## 2026-09-29 同步

本次以本地 `subproject` 的 2026-09-29 快照为来源，兼容回迁 DSH 更新。DSH 底座仍锁定 `141eb6fef83422698aef7a981029e843e8161534`（0.1.0-rc.10），没有宣称整仓升级到 0.2.0-rc.1。上游 0.2 的会话格式已升为 4，本地仍为 0；现有对话、计费、权限和原生压缩继续使用本地已部署协议。

| 来源 | 采用内容 | 本地适配 |
| --- | --- | --- |
| DSH `6a6f350b9437cf24e34a34f39ee4dfd107897d0c` | 工具调度异常时补齐调用结果 | 共用 `ToolCallRecovery`，保留旧消息格式、原始异常和副作用未知提示；仅保留未完成调用信息 |
| DSH `d55f434cdfec3b064e479c42d5d46659d4f9aac3` | 模型选择等待反馈 | 复用 `StateDot` 和每会话目录，兼容图片质量、比例及选择后返回菜单 |
| DSH-better-sidebar `98a446bbfcf7988d9feb2c9144a29d61193d8ca1`、`5c95002641643b01fba1d5fac8057c8d294b7015` | 多分支刷新、共享目录请求、取消过期读取 | 保留本地图标、工作区围栏、预览和展开状态；失败分支保留已有行 |
| Open Terminal `b58442aa8599755525878f917b621e0145b0e8f7`，0.14.0 | 技能资源、用户 shell 读写、日志轮换游标、MCP 鉴权 | 保留用户与会话所有权、文件根路径检查、Office 预览、Range 下载和进程回收；目录扫描及日志读取合并线程派发 |
| Drama Skills `4e48ccbf0f77da757d7cacc6937b1cc59c124845`，0.8.1 | 11 阶段、247 个上游资源 | 沿用可选技能卡、当前用户工作区与本地运行约束；资源哈希见技能内 `UPSTREAM.json` |
| Smart Charts `fdb5dcba78ae650b572a347160176d1f9491870e`，8.4.0 | 数据画像、32 类图表、离线地图 | 保留主动调用、离线 ECharts 和固定 Python 依赖版本；来源哈希见技能内 `UPSTREAM.json` |

## 已检查但不重复引入

- DSH 新版后台默认模型保存与 Terminals 0.2.4 管理接口的用户头校验，本地已有相应保护。
- `dsh-message-copy-enhance` 0.2.1 没有本轮需要重复合入的变化。
- `dsh-univer-office` 的滚动服务等待修复面向 Univer 实例，本地虚拟表格未使用该接口。
- 新版 DSH 遥测、Session Log 上传与浏览器插件未启用；better-sidebar 移除路径围栏的改动未采用。

## 验证约束

使用无密钥的真实 ACP 回放、GUI 检查、隔离终端测试、技能回归与构建后服务验证。Smart Charts 原始回归中两项包装约束与本地有意不同：DSH 主动调用元数据、精确固定的依赖版本。保留这些本地约束，单独记录功能测试与包装检查结果，不把上游全部测试声明为通过。

构建使用当前主目录与明确版本标识。发布前检查活动对话和任务，连续三次空闲并在替换前复核；保留当前生产镜像作为回滚版本。正在使用的 Executor 不因镜像标签变更被强制回收。
