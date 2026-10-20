# 2026-10-20 压缩进度提示

用户要求图标和文字居中，显示“正在压缩…可能需要几分钟…”，运行中有可见动态反馈。原 `CompactionProgress` 引用了未定义的 CSS Module 类，SVG 和文字未通过同一行布局对齐。修复补齐垂直居中、主题文字色和内容字号，复用现有 `compactionLeading` 图标尺寸及间距，并复用 `TextShimmer`。自动、手动压缩继续使用同一个组件；没有增加计时器、网络调用、按钮或新的加载组件。中英文文案沿用语言字典；减少动态效果时保留静态状态文字，结束后撤下运行状态。双语 README 和现有 ChatView 文案断言同步更新。

候选为 `0.8.0-20261020-021000`，证据目录为 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261020-021000/`。私有目录完成类型检查、浏览器 bundle 和 WebUI 构建。Worker 继承线上 `0.8.0-20261019-223600`，完整 28,935 个运行时文件中仅替换 `ui-chat/lib/client.js`；此前四项 Host 自动压缩修复和静态 DSH Shell 均保留。WebUI 6,974 个文件逐一匹配打包清单，保留先前 immutable 资源。工作树 13,628 个生成文件保持不变；未修改 `subproject/`、`version.ms` 或 `VERSION_NOTES.md`。

验证结果：

- `private-gui-final.log`：635 个 GUI 测试文件通过，10,318 项通过、1 项跳过。初次执行仅旧文案断言失败；同步现有断言后重跑全 GUI 通过，没有关闭测试。
- `focused-gui.log`：ChatView、手动压缩生命周期、共享流光组件共 171 项通过。
- `browser-compaction.json`：实际 Chromium 运行产品源码组件，桌面 1,280、手机 390/320 像素宽度，明暗主题、中英文及两档字体共 24 组通过。图标与文字纵向中心差为 0，图标与文字有间距，无横向溢出；动画时间前进、减少动态效果时动画数为 0，结束后状态消失，无页面异常。该检查是隔离组件浏览器验证，并非生产上游压缩调用或全页面 e2e。
- `packaged-verification.json`：实际镜像内 Worker/WebUI 完整 SHA256 清单与候选逐项相符，镜像启动配置和环境保留，13,628 个工作树生成文件及冻结产品输入保持不变。
- `worker-client-verification.json`：84 个客户端产物、73 个动态工厂的注册名和模块依赖与线上基线一致。
- `worker-packaged-smoke.json`、`webui-smoke.json`：实际候选镜像在无网络、无生产挂载的独立状态中通过 Worker 新建、重命名、历史、搜索、WebSocket、鉴权、HTML、健康和 WebUI 启动/版本检查。
- `private-replay-result.json`：规定的 `DSH_SNAPSHOT=replay test:web` 已实际执行，完整构建在上一轮已有的 `context-budget.spec.ts`、`token-meter.spec.ts` 测试夹具类型错误处失败，浏览器回放未执行，不能描述为全量网页通过。未刷新样本或放宽类型检查。
- 修改的进度组件 lint 和中英字典检查通过，README 配对通过，`git diff --check` 通过。对整份既有 ChatView 测试文件的 lint 仍报告原第 345 行超长；本轮仅替换第 4153/4169 行旧文案断言，未将该文件整体 lint 描述为通过。

用户随后提供红色“未能生成有效摘要”截图。只读检查近期真实会话多帧 Zstandard 事件后，找到 GPT 原生压缩的失败：`summary is not smaller than the shadowed content (921893 estimated framed tokens >= 99634)`。这次返回没有通过本地缩小校验，原始上下文保留；同源的另一条 DeepSeek Flash 分支完成文本摘要，记录 273 条历史项被压缩。92.2 万是本地根据原生加密窗口得出的估算，不是已证实的上游实际用量。当前原生适配器以输出窗口 JSON 字节长度估计 `NativeContextBlock.tokens`，该策略可能受密文、重放缓存等开销影响；本次只修复进度展示，没有篡改 token 数、跳过缩小校验、静默切换摘要模型或将这项后端问题宣称解决。诊断只读取生产事件，没有发送生产模型请求或修改会话。

上线和上线后检查的实际状态以候选目录 `production-verification.json`、`production-readonly-tests.json`、`production-bundle-tests.json` 为准。沿用用户“直接更新，然后测试”的授权，只切换固定的 WebUI 和四个 Worker，比较排序后的完整持久挂载、内存限制，并验证切换时存在的 Executor 不重启。

候选已实际上线，WebUI 与四个 Worker 全部健康，生产 Compose 已固定新镜像，完整挂载与内存配置保持一致，切换时存在的一个 Executor 容器 ID、镜像和启动时间保持不变。上线后 WebUI 版本、首页及 13 个入口资源字节验证通过；四个 Worker 的 HTML、鉴权、会话列表、模型目录、已有历史读取、WebSocket ping 和实际 UI bundle SHA256 验证通过。启动日志抽查未见 ERROR、Traceback、HTTP 5xx，五个固定容器 RestartCount 为 0、OOMKilled 为 false。没有对真实生产会话重新发起压缩，也没有声称 GPT 原生压缩异常已被这次发布修复。
