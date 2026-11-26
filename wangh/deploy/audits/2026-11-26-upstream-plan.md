# 2026-11-26 核心组件和插件升级计划

核查起点为 WanglabAI `0.10.1-rc4.10`。以下基线取自运行镜像、源锁和上次移植记录。候选取自 11 月 26 日的官方发行记录。上游版本号与 WanglabAI 产品版本分别维护。

## 交付顺序

0.10.2 已于 2026-11-26 13:02（北京时间）在生产 3001 上线。WebUI、四个 Worker 和 LanguageTool 均通过健康检查，TeX 使用通过全部 43 个期刊模板验收的镜像。线上校对接口对英文错词返回了对应建议。四项宿主 GPU 服务完成切换，本次没有数据库迁移。生产 DSH 源锁仍为 0.2.2-rc.1。

1. **0.10.2 插件和图书馆。** 同批交付现有搜索、课题组计费、队列、只读编译和上传修复。候选包括 PDF.js 6.5.438、Yjs 13.6.33、pycrdt 0.14.13、KaTeX 0.19.1、PyMuPDF 2.2、Tesseract 5.5.4、LCPU 2025.1 与英文 LanguageTool 6.8。YaLafi 1.5.0 已是当前发布版。固定现有向量模型与 2560 维索引，四个图书馆推理服务统一使用 GPU0。当前驱动不能加载 ONNX Runtime 1.32.0 的 CUDA 13 Provider，选用在本机通过真实推理的 CUDA 12 构建。
2. **DSH 0.2.3 集成候选。** Node 24.22.3 与 alpha.2 的纯上游测试已完成。接下来依次合并会话、客户端、工具与模型改动，验证旧会话双向回读、已打开页面重连和本地账单，再选定生产源锁。具体提交和冲突分布见下文。
3. **Open Terminal、Terminals 和 Open WebUI。** 三套本地覆盖分别回移文件、会话和认证修正。新聊天存储和工作区到期清理分别演练已有数据恢复。

## 核心组件

| 组件 | 当前使用 | 候选 | 采用范围与验收 |
| --- | --- | --- | --- |
| Open WebUI | 分叉基线 0.8.10，上次从 `b0e6098e9` 定向移植 | [0.13.5](https://github.com/open-webui/open-webui/releases/tag/v0.13.5) | 首批评估登录、审计、文件处理、对话打开和懒加载。上游逐消息存储、终端授权及目录工作区涉及数据格式和客户端，单独演练旧聊天、分享、目录与在线页面恢复。 |
| Open Terminal（Executor 内） | 0.17.13 | [0.18.6](https://github.com/open-webui/open-terminal/releases/tag/v0.18.6) | 先移植文件及主目录修正。用本地 Executor 验证多端 PTY、断线重连、进程回收、NFS 权限和 `MAX_SESSIONS=0`，再决定是否接入新目录与技能接口。 |
| Terminals（WebUI 内） | 0.4.2，含本地 policy/session 接口 | [0.5.1](https://github.com/open-webui/terminals/releases/tag/v0.5.1) | 首批比较 CPU、内存、存储限额实现，验证用户隔离、XFS 和 cgroup。Machines 别名、模板迁移及到期删除工作区分别评估，已有文件生命周期沿用产品约定。 |
| DeepSeek Harness | 0.2.2-rc.1，Node 24.12.0 | [0.2.3-alpha.2](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.2.3-alpha.2) | 插件首批沿用 rc.1 运行线。内核从 rc.1 直接准备 0.2.3 隔离候选，rc.5 用于定位改动来源。详见下方采用路线。 |

### DSH 0.2.3 采用路线

截至 11 月 26 日，远端 Git 标签和 npm 都只有 `0.2.3-alpha.1`、`0.2.3-alpha.2`，GitHub 将 `alpha.2` 标为预发布。npm 的 `alpha` 指向 `0.2.3-alpha.2`，`latest` 和 `next` 指向同为预发布的 `0.2.2-rc.5`。待 0.2.3 发布正式标签时重新锁定提交，并重跑本节验收。[官方发行页](https://github.com/deepseek-ai/deepseek-harness/releases) [npm 版本元数据](https://registry.npmjs.org/@deepseek-ai%2Fdsh)

当前公司源锁为 `66491b05e3f05ad35bcdd4f6cd7ed26041d9e3db`。公司同步工具对当前 `wangh/dsh` 实际运行如下两次，联网与已填充缓存下的 `--offline` 重跑均返回冲突。rc.5 是 alpha.2 的祖先，两者之间仍有 2,348 个提交。采用 alpha.2 一次性核对合同，rc.5 仅用于追踪回归来源。

```bash
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh --ref dsh=9c2670d3bce5275e0d1610272958121af87787bb
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh --ref dsh=4b399c39a6d1479cd84ca591b4d7c88e24d38a96
```

| 候选 | 实测结果 | 主要冲突 |
| --- | --- | --- |
| 0.2.2-rc.5 | 退出 `2`，226 条路径 | Client 111、会话快照 25、子 Agent 18、API 13、Web 工具 11、LLM 9，以及依赖锁。 |
| 0.2.3-alpha.2 | 退出 `2`，396 条路径 | Client 189、会话快照 28、子 Agent 26、Web 工具 22、LLM 18、API 15、Compaction 9、Core 9、Cordis 扩展 3，以及依赖锁。 |

独立检出的 alpha.2 在 Node 24.22.3 / pnpm 11.28.5 通过冻结锁安装并编译 Linux x64 glibc 原生 addon。将安装设置为 `CI=true` 可沿用上游 CI 跳过 bare cache 工作树的开发钩子。V3→V4、cwd、DeepSeek Search、Cordis Host 和 PTC `run-code` 的 33 个上游测试文件通过 669 项。JSONL、Session history/projections、Host/Client transport 和 Connection 的 42 个文件通过 1,286 项，跳过 1 项。PTC 和 Compaction 的 39 个文件在复测后通过 1,608 项，跳过 2 项。该批次初次有 22 项失败，`bwrap` 遮蔽了 Node 与源树所在的 `/tmp`，将检出和工具链移到 `$HOME/.cache` 后，涉及的两个文件通过 87 项，跳过 2 项。Wanglab overlay 的合并、真实旧页面重连、账户账单和旧 Worker 回读仍待候选联测。

1. **插件先发。** 沿用 rc.1/Node 24.12.0，对本地已经接入的插件逐项完成对应验收。新版 Sidebar 若使用 alpha 的 Cordis slots、menu/factory 或会话面板合同，只移植可复用的本地行为，其余随内核候选验证。搜索和 Fetch 分开核对路由、工具反馈及账单回执，保留 Wanglab 的授权模型、终端出口和现有用户界面。[既有 DSH 插件移植记录](2026-11-15-dsh-plugins.md)
2. **在临时工作树合并。** 用 `upstreams.json` 的 `exclude` 和当前 Wanglab 源还原同步工具的三方合并，将本地修改和先发的插件变更一起按 Node/锁、Host/Session、WebUI/Cordis、工具/模型分批处理。校验根 `Dockerfile` 的 DSH build/Worker 和 `Dockerfile.runtime` 的同一 Node 来源与启动断言。alpha.2 的 engine 为 `^24.22.3 || >=26.13.1`，隔离候选固定 Node 24.22.3 和 pnpm 11.28.5。重新生成锁后用 `--frozen-lockfile` 构建，核对 `wangh/runtime/wanglab.patch.yml` 中 gateway、Executor FS、subprocess、附件、spill 及工具的实际加载。将已解决冲突的源树放入隔离的 Wanglab 检出，临时清单中的 DSH 基线设为该固定 SHA。紧接着在同一临时检出运行 `update --source dsh --ref dsh=4b399c39a6d1479cd84ca591b4d7c88e24d38a96 --yes`，由同步工具生成 overlay、fingerprint 和 runtime 源元数据。通过 `check --source dsh` 和 `verify --source dsh --offline` 复核可重放性，验收通过后将源码与生成记录一并并入。[同步工具](../README.md)
3. **锁定浏览器和工具合同。** 对本地 `legacy`、`rc1` 及新页面走真实 WebUI BFF 与 Worker，检查 `session.history`、`session.page`、`session.projections`、`session.follow`、HTTP/WS 流、归档资源、重连草稿、编辑/fork、上传及重新绑定。只有旧资产通过重连和发送才沿用 `rc1` 兼容身份。复核 Cordis API/slot、插件生命周期和资源包。alpha.2 的 PTC 只保留 TypeScript，Node runtime 默认按 live Agent 保留 REPL，需核对旧 Python PTC 轨迹仍可显示，并验证新 Node PTC 的工具输出、状态清理和 Executor 权限。上游重开历史会话时忽略旧 `working-directory/change`，根据初始项目和后续 Host `workspace-root/change` 选择当前目录。核对本地 rc.1 曾写入该旧事件的会话如何恢复，并验证历史 cwd 下的相对图片、链接、工具路径和跨会话边界。通过真实工具列表验证新增 schema，并核对 provider credential、Search/Fetch、路由及实际回执一致。[rc.1 兼容验收记录](../DSH_0.2.2-rc.1_ADOPTION.md)
4. **演练历史数据和发布回退。** 首包沿用 JSONL 会话存储。alpha.2 默认 base 仍挂载 JSONL，逻辑事件版本仍为 V4。SQLite Session provider 为可选，其第一次读写会导入 JSONL，后续新事件写入 SQLite，需另行演练和批准。对临时数据运行 V3 冷迁移、现有 V4 历史及压缩日志、打断恢复、暂停续聊、fork 关系和附件字节校验，另测候选写入后由旧 Worker 重开。完成 WebUI、Worker、Executor 的配对构建和隔离联测后，记录统一镜像标识、旧静态产物归档和回退路径。若旧 Worker 读不了候选新写入的日志，先验证可逆写入或数据恢复路径，再进入生产切换。[发布验收](../acceptance/README.md)

## 主要插件和模型

| 组件 | 已用版本及官方候选 | 验证顺序 |
| --- | --- | --- |
| PyMuPDF、Tesseract | PyMuPDF 1.26.7 → [2.2](https://github.com/pymupdf/PyMuPDF/releases/tag/2.2)。镜像中系统 CLI 为 5.3.0-2，PyMuPDF 内嵌 OCR 实测 5.0.0-alpha。[Tesseract 5.5.4](https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.4) | 优先验证候选 wheel 自带的 OCR。用同一批扫描、双栏及表格 PDF 对比段落、引用页码、译文锚点和识别结果。 |
| PDF.js | 页面与 worker 5.4.149 → [6.5.438](https://github.com/mozilla/pdf.js/releases/tag/v6.5.438) | 单独升级页面和 worker，联测阅读器选字、高亮、搜索、写作预览及 SyncTeX。 |
| 写作编译及英文校对 | 本地 TeX Live 2024 → LCPU 2025.1。通用 [TeX Live](https://www.ctan.org/pkg/texlive) 已有 2026，核查时 LCPU 镜像未提供 2026 标签。LanguageTool 独立稳定 ZIP 6.6，源码与 Maven 有 [6.8](https://github.com/languagetool-org/languagetool/blob/v6.8/languagetool-standalone/CHANGES.md)。YaLafi [1.5.0](https://pypi.org/project/yalafi/) | 编译器以 LCPU 2025.1 的固定镜像为候选，验证期刊模板、中英文字体、增量编译和同步定位。校对保留现有 en-US 组合。 |
| 协作与公式 | Yjs 13.6.27 → [13.6.33](https://github.com/yjs/yjs/releases/tag/v13.6.33)，pycrdt 0.12.47 → [0.14.13](https://pypi.org/project/pycrdt/)，KaTeX 0.16.22 → [0.19.1](https://github.com/KaTeX/KaTeX/releases/tag/v0.19.1) | 分别验证历史文档回放、多人断联重连及已有公式渲染。 |
| 检索与识别 | Qwen3-Embedding-4B `5cf2132`、BGE reranker `953dc6f`、DocLayout ONNX `ee7c3d7`、Qwen3-8B `b968826` | 本次采用 ONNX Runtime GPU 1.26.0。在 14 页、269 个版面区域上复核坐标、标签和置信度，与 1.23.2 相同。四路并发实测峰值 31,254 MiB，均在 GPU0。1.32.0 需要 CUDA 13。 |
| 浏览器与内置技能 | Executor 的 agent-browser 0.33.2 → [0.45.0](https://github.com/vercel-labs/agent-browser/releases/tag/v0.45.0)。短剧技能 0.11.2 加 0.12.1 定向移植 → [0.13.0](https://github.com/zenstory-ai/drama-skills/releases/tag/v0.13.0) | 先验证 Chromium、代理及会话隔离。短剧优先移植字卡和字幕修复；保留现有工程格式。Smart Charts 本地基线 8.4.1，Context/Sidebar 是既有选择性移植，新 Sidebar 依赖更高的 DSH 候选。 |

## 更新流程

1. 图书馆工作流修复单独成候选，沿用当前模型、向量维数及索引。检查同一用户多篇论文、同一 PI 下多个组、冷缓存并发、PI 账单及源版本切换。宿主四项服务按[图书馆运行说明](../../docs/library-development.md)验证 GPU0。
2. 为上表首批修复逐组件选定上游提交。在根目录的 OpenWebUI 代码定向移植。DSH、Terminals、Open Terminal 使用[同步工具](../README.md)在临时工作树执行 `dry-run --source 名称 --ref 名称=提交`，检查本地 overlay 与运行时覆盖。选定变更后更新相应锁和移植记录。参考仓库保留本地检出版本。
3. 在隔离候选运行组件测试和 WebUI、Worker、Executor 联测。DSH 0.2.3、PDF 阅读器和编译器使用独立候选，以便定位兼容性问题。上游聊天迁移和工作区到期删除涉及已有数据，需要专门的数据与回滚方案。
4. 为已验收候选构建对应角色的镜像，运行[发布验收](../acceptance/README.md)，登记统一构建标识。经授权后更新生产 Compose，沿用“可以浏览，对话与后台任务空闲”条件，只切换需要更新的服务。确认线上版本、健康状态、真实检索与账单；保留可回退镜像。
