# 2026-09-22 上游对照与 Grok 4.7 修正

## 本轮修复状态

Grok 4.7 的连接记录缺少 `catalogProvider: xai`，因此原生搜索得到 `unknown/openai-responses`。当前安装的 Pi AI 0.85.1 也没有该模型条目；检查 0.86.1 发布包后确认仍未收录，单纯升级依赖不能解决本次问题。

通过现有管理 API 保存并核实的线上配置：

- Grok 4.7 连接明确标记为 xAI，补齐搜索及工具能力标记，管理接口执行现有缓存失效流程。
- 模型记录保存 `dsh.reasoning: high` 和 xAI 的 `supportsLongCacheRetention: false`；默认思考配置需要下述源码更新后才会投射到目录和请求。
- 保留管理员设置的 256,000 上下文容量和 220,000 压缩阈值。
- Grok 4.5 的遗留启用记录已停用，历史对话保留。

已完成、尚未构建部署的源码及部署配置：

- 在现有 `WANGLAB_MODEL_REASONING_OVERRIDES` 中声明 Grok 4.7 的 `low / medium / high / xhigh`，不提供 `off / minimal / max`。
- 目录和每轮请求共享显式 `dsh.reasoning` 默认值；布尔型 `reasoning` 能力标记不会误作思考档位。
- 连接编辑器复用原有输入框、选择框和移动端布局，增加中英双语“模型提供方”，保存时保留其他元数据，修改提供方时清除冲突的旧字段。
- New API 当前基础报价为输入 1.75、输出 5／百万 tokens，已更新静态价格表，并移除 Grok 4.5 条目。

本轮没有重启服务、替换镜像或修改 `VERSION_NOTES.md`。

## 核对范围

| 本地上游目录 | 当前版本／提交 | 本轮重点 |
| --- | --- | --- |
| `subproject/deepseek-harness` | 0.1.7-alpha.1，`c36a83ff6b` | 模型配置、流式工具参数、滚动、资源版本、压缩 |
| `subproject/deepseek-harness-desktop` | 0.16.0-beta.1，`d81674f` | 模型配置预设、工作区语义、复用原生弹窗 |
| `subproject/pi` | 0.86.1，`3390bd936` | 模型目录、推理参数及当前补丁的兼容性 |
| `subproject/DEEIX-Chat` | 0.4.3，`d472483` | 提供方和协议分离、xAI 工具、断线恢复、渲染缓冲 |
| `subproject/open-terminal` | 0.13.0，`542094a` | 终端归属、输入锁、文件读取及比较、技能发现 |
| `subproject/terminals` | 0.2.4，`80c6cc8` | 管理接口与用户代理隔离、生命周期、数据库配置 |
| `subproject/open-webui` | 0.11.3，`0a7c158` | 模型配置保存、默认模型、共享权限和现有表单 |

当前 `wangh/dsh` 的版本标记仍为 0.1.0-rc.10，但已包含多批定向移植；不能仅凭版本号判断功能是否缺失。以下结论来自对应实现的对比，不是把更新日志整体视为待办。

## 建议优先采用

### 1. DSH：大工具调用参数只在结束时解析

上游提交 `a0f59aac40` 修补 Pi AI 0.85.1 的六个流式适配器：增量阶段只累计工具参数，完成时解析 JSON。我们安装的 Responses 实现仍在每个增量上解析已经累计的全部参数，大参数会反复消耗 Worker 的事件循环，影响同一进程里的其他会话。

这是最值得优先移植的独立补丁，可合并进现有 Pi 补丁并复用上游 `tool-argument-streaming.spec.ts`。移植时保留最终参数解析、取消和错误收尾，不额外增加一套缓冲器。需要验证 Responses、Chat Completions 和 Anthropic 的完整工具参数及取消路径；本轮尚未移植该补丁。

来源：[上游补丁](../../subproject/deepseek-harness/patches/@earendil-works__pi-ai@0.85.1.patch)、[上游回归测试](../../subproject/deepseek-harness/packages/llm/llm-pi-ai/tests/tool-argument-streaming.spec.ts)。

### 2. DSH：长对话滚动和宽度拖动

提交 `19e5af7ded` 用外层行的二分查找定位当前轮次，减少滚动时逐个测量 DOM；`97daa6a799` 在没有拖动时直接跳过宽度手柄的指针事件，并减少 React 状态更新。这两项对应此前长对话刻度与拖动卡顿的反馈。

上游已经重组聊天视图与过程分组，相关文件在我们当前结构中并非一一对应。适合移植查找和事件调度逻辑，保留我们的磨砂样式、刻度、文件区及轮次统计。必须检查展开过程、历史分页和跳转后的阅读位置。

来源：[ChatViewport](../../subproject/deepseek-harness/packages/client/ui-chat/src/client/chat/use-chat-viewport.ts)、[宽度手柄](../../subproject/deepseek-harness/packages/client/ui-conversation/src/client/skeleton/ConversationWidthControls.tsx)。

### 3. DSH：资源版本与重启恢复

提交 `b1921cf56d` 统一启动与 HMR 的资源版本生成，同一份产物重启后仍保持相同版本；错误版本的请求不会返回另一份资源。适合结合我们已有的前后端构建标识和多 Worker 部署检查，减少重启后的资源缓存失配。

当前实现已经有内容散列、构建版本校验和帧级通知合并。应针对版本一致性和恢复场景补齐差异，避免重新加入重复的缓存层。

来源：[上游资源模块](../../subproject/deepseek-harness/packages/client/modules/src/index.ts)、[现有通知调度](../dsh/packages/client/runtime/src/client/sessions/notifier.ts)。

### 4. DEEIX-Chat：配置结构和断线恢复的约束

DEEIX 明确区分模型身份、提供方、协议和任务类型。其 xAI 适配器复用 Responses 主实现，只扩展 xAI 的工具类型、引用和用量字段；这适合我们现有的原生适配器架构。本轮修正同样保持 xAI 身份与 Responses 协议分离，未再新增一个重复的 Grok 请求实现。

它的流恢复使用用户、运行 ID 和递增序号鉴权回放，并限制事件数量、单事件大小及订阅缓冲；运行租约与浏览器连接分离。可以吸收这些边界测试到我们的 DSH 日志和重连流程。它采用 Go、Redis 和 React 的组合，不应再平行接入第二套会话状态服务。

来源：[模型协议配置](../../subproject/DEEIX-Chat/backend/internal/application/channel/model_catalog.go)、[xAI 扩展](../../subproject/DEEIX-Chat/backend/internal/infra/llm/xai.go)、[流恢复](../../subproject/DEEIX-Chat/backend/internal/application/conversation/generation_stream.go)。

## 已有实现与暂缓项

- **终端隔离及可靠写入已经吸收。** 现有 Open Terminal 代码具有用户／会话归属、输入锁和重复连接保护；Terminals 的管理接口也已拒绝用户代理请求。Word 段落／表格顺序和修订读取已移植，文件比较还保留了我们额外的工作区根目录校验。没有必要用新版本整文件覆盖这些本地修正。
- **保留每用户独立执行容器。** Open Terminal 0.13.0 的同容器多用户模式只是目录和账号划分，不能替代我们现有的用户隔离。
- **终端技能发现先统一目录。** 0.13.0 新增 `.agents/skills` 等路径发现，但我们已有 DSH 技能注册与市场。适合复用扫描、去重和支持文件枚举，先统一到现有注册入口，避免同名技能被两套服务重复启用。
- **Open WebUI 配置保存值得继续吸收。** 默认模型选择保存失败回滚、编辑模型保留已有共享授权、保存后刷新异常释放按钮，均可在现有组件内定向采用。我们的“新用户默认模型／置顶模型”、中文用语和取消评分功能仍以本地语义为准。
- **DeepSeek 官方适配器的 Messages-only 变更需要适配。** 上游 `99e22ebbeb` 收紧了官方 DeepSeek 适配器。我们同时经过 New API 和 Pi 路由，不能据此把所有现有连接协议一起切换；应保留每个连接明确选择的协议。
- **压缩预算规则可借鉴，数值不能照搬。** 上游增加显式输出预留，摘要上限可跟随余量，默认达到 65,536；我们已有 16,384 摘要预算、降低摘要思考等级和管理员压缩阈值。适合吸收预算校验，不能直接扩大摘要上限或覆盖管理员阈值。
- **不叠加 DEEIX 打字动画。** 其正文按 50ms、思考按 40ms 合并，并分批追赶文本；我们已有按帧合并通知。再叠加会增加实际内容到显示之间的延迟。其 HTML 内公式处理可以提供回归案例，保留现有单套 Markdown／KaTeX 渲染。
- **暂不整体替换 DSH 核心。** 新版包含会话 V3/V4 迁移、消息结构和聊天分组变化，应先验证历史对话、分支、编辑重发、工具结果、原生压缩检查点和账单回放，再考虑基线升级。

## 本轮验证

- 前端连接配置：24 项通过；连接编辑器 Svelte 编译通过，无警告；中英翻译可读取。
- 后端目录、思考策略、连接解析和搜索路由：154 项通过。同步修正三处过时的测试预期／替身：草稿查询使用 `has_run_for_chat`，移除自定义默认模式后回到 Chat。
- DSH 原生模型序列化与托管搜索：73 项通过，包括 Grok 4.7 四档请求、默认 high、拒绝不支持的档位、函数工具格式，以及没有可见思考文本时加密思考状态的多轮回传。
- 当前 New API 上游实测：Grok 4.7 函数调用 HTTP 200，约 4.95 秒；原生联网搜索 HTTP 200，约 5.66 秒；均返回加密思考状态。测试仅用于确认联通和格式，不代表常态延迟基准。
- New API `/api/pricing` 返回 `model_ratio=0.875`、`completion_ratio=2.857142857142857`，对应基础输入 1.75、输出 5／百万 tokens；没有进行汇率换算。
- 相关文件 `git diff --check` 通过；临时测试容器已自动删除，没有构建新镜像或启动预览服务。

Grok 4.7 能力依据：[模型说明](https://docs.x.ai/developers/grok-4-7)、[思考等级说明](https://docs.x.ai/developers/model-capabilities/text/reasoning)。官方上下文上限不覆盖本地管理员设置，官方价目不替代 New API 报价。
