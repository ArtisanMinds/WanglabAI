# Upstream Backport Plan (`open-webui/open-webui` `v0.8.12`)

> 本次定向回移作为本地 `0.6.0` 发布范围执行。

## 1. 基线与目标

- 本地当前分支: `dev`
- 本地当前提交: `49308b051`
- 本地历史上游基线: `merge/upstream-v0.8.10.1` -> `af8fee06b`
- 官方参考版本: `open-webui/open-webui` `v0.8.12` (`9bd84258d09eefe7bf975878fb0e31a5dadfe0f8`)

本文件只定义一件事:

**不做整仓 merge，只做定向 backport。**

并且遵守下面四条硬规则:

1. 不恢复已经主动删掉的 product 功能。
2. 不用 upstream 的整文件替换本地核心文件。
3. 保持本地独立的 Responses API 架构:
   - `backend/open_webui/routers/response.py`
   - `backend/open_webui/utils/openai_responses.py`
4. 只吸收 upstream 的优化逻辑、边界处理和方法，不推翻现有设计。

---

## 2. 差异清单

### 2.1 本地主动删减的模块

这些不是“落后”，而是已经确认过方向的删减，默认不回收:

- `channels`
- `knowledge`
- `memories`
- `signup / SMTP / LDAP / user status`
- 部分 `community sharing / review / evaluation`
- 部分内建图片与相关 UI 面板

### 2.2 本地新增且必须保留的能力

这些是本地分叉的核心竞争力，不允许被 upstream 默认实现覆盖:

- `credit / subscription` 体系
- 多 provider 路由拆分:
  - `backend/open_webui/routers/anthropic.py`
  - `backend/open_webui/routers/gemini.py`
  - `backend/open_webui/routers/mix_think.py`
  - `backend/open_webui/routers/response.py`
- 独立 Responses API 转换层:
  - `backend/open_webui/utils/openai_responses.py`
  - `backend/open_webui/utils/provider_models.py`
  - `backend/open_webui/utils/model_cache.py`
- 上下文预算与 token 控制:
  - `backend/open_webui/utils/context_budget.py`
  - `backend/open_webui/utils/context_limits.py`
  - `src/lib/components/chat/MessageInput/TokenArc.svelte`
- 响应耗时 / 成本展示:
  - `src/lib/components/chat/Chat.svelte`
  - `src/lib/components/chat/Messages/ResponseMessage.svelte`
- 图片输出后处理:
  - base64 markdown 图片本地化
  - 外链图片本地化
  - 图片下载链接补充

### 2.3 当前高冲突区

下面这些文件只能“提取方法”，不能做整文件覆盖:

- `backend/open_webui/utils/middleware.py`
- `backend/open_webui/routers/openai.py`
- `backend/open_webui/routers/ollama.py`
- `backend/open_webui/routers/response.py`
- `backend/open_webui/utils/openai_responses.py`
- `src/lib/components/chat/MessageInput.svelte`
- `src/lib/components/chat/Messages/ResponseMessage.svelte`
- `src/lib/components/chat/ModelSelector/*`

---

## 3. 保护区清单

### 3.1 后端保护区

以下逻辑必须原样保住:

- `backend/open_webui/routers/response.py`
  - 当前独立 Responses API 路由结构
  - 当前 credit 计费接入
- `backend/open_webui/utils/openai_responses.py`
  - 当前 chat -> responses 转换逻辑
  - 当前 responses stream -> chat completion stream 转换逻辑
- `backend/open_webui/utils/middleware.py`
  - `process_assistant_output_images()` 及其调用链
  - markdown base64 图片本地化
  - 外链图片本地化
  - 图片下载链接补充
- `backend/open_webui/utils/context_budget.py`
  - 本地上下文预算策略
- `backend/open_webui/utils/credit/*`
- `backend/open_webui/utils/subscription_*`

### 3.2 前端保护区

以下页面和交互默认不接受 upstream 覆盖:

- `src/lib/components/chat/Messages/ResponseMessage.svelte`
  - 响应耗时
  - 总耗时
  - 成本/价格展示
  - 本地简化后的消息动作设计
- `src/lib/components/chat/MessageInput.svelte`
  - 当前输入区布局
  - Thinking/Instant 交互
  - 终端/工具选择方式
- `src/lib/components/chat/ModelSelector/*`
  - 当前模型菜单和模型展示逻辑
- `src/lib/components/chat/MessageInput/TokenArc.svelte`
  - 当前 token/context 预算反馈

### 3.3 产品边界保护区

下面这些产品面功能明确不回收:

- `channels`
- `knowledge`
- `memories`
- `playground`
- upstream `evaluations / reviews / community` 流程

---

## 4. 第一批: Responses API 修正回移

目标:

- 保持本地独立 `response.py` / `openai_responses.py`
- 只回移 upstream 在 Responses API 上的稳定性修正
- 不把逻辑重新折回 `routers/openai.py`

### 4.1 必回移点

#### A. `response.completed` 带出 `response_id`

本地位置:

- `backend/open_webui/utils/middleware.py:606`
- `backend/open_webui/utils/middleware.py:909`

upstream 价值:

- 在 `response.completed` 时，除了 `usage` 和 `done` 之外，再带出 `response_id`
- 为后续 `previous_response_id` 续轮做准备

本地建议:

- 保持 `handle_responses_streaming_event()` 结构不动
- 只把 `response.completed` 的 metadata 从:
  - `{"usage": ..., "done": True}`
- 增强为:
  - `{"usage": ..., "done": True, "response_id": ...}`

#### B. Responses API 流式续轮的 `previous_response_id`

本地位置:

- `backend/open_webui/routers/response.py:59`
- `backend/open_webui/utils/openai_responses.py:197`
- `backend/open_webui/utils/middleware.py:4320`

upstream 价值:

- 允许 compatible backend 以 server-side stored response 为锚点续轮
- 在工具重入、多轮 tool use 时更稳

本地建议:

- 保持独立 `response.py`
- 不引入 upstream 的 `/responses` 路由实现方式
- 只做三件事:

1. 在 `middleware.py` 里记录最近一次 `response.completed` 的 `response_id`
2. 在发起下一轮 Responses API 请求时，把 `previous_response_id` 放进新 payload
3. 在 `utils/openai_responses.py` 的 payload 转换函数里保留/透传 `previous_response_id`

注意:

- 这里是“加能力”，不是强制启用
- 最好做成开关控制，默认可关闭
- 如果 provider 兼容性不稳定，保留现有非 stateful 路径作为兜底

#### C. 流式 tool re-invocation 去重

本地位置:

- `backend/open_webui/utils/middleware.py:4218`
- `backend/open_webui/utils/middleware.py:4320`

upstream 价值:

- 避免 Responses API 在 re-invocation 场景下重复执行已经有结果的 tool call
- 防止重复 tool call / 重复 function_call_output

本地建议:

- 保持当前 while-loop 和 tool retry 结构
- 在进入下一轮 tool 执行前，基于 `function_call_output.call_id` 建立 `handled_call_ids`
- 只对“还没有 output 的 function_call”再次执行

这是第一批里最关键的稳定性修正之一。

#### D. `prior_output` / `full_output()` 前缀显示

本地位置:

- `backend/open_webui/utils/middleware.py:3440`
- `backend/open_webui/utils/middleware.py:4320`

upstream 价值:

- Responses API 每次 re-invocation 的 `output_index` 都是相对当前轮次重新计数
- 如果直接把所有历史输出继续堆在一个 `output` 列表里，索引和流式增量容易错位

本地建议:

- 保留当前主循环结构
- 吸收 upstream 的思路:
  - 工具调用完成并进入下一轮模型生成前，把当前 `output` 暂存为 `prior_output`
  - 新一轮 streaming 使用一个新的 `output` 列表接收 event
  - 对外展示时使用 `prior_output + output`
- 这样能在不破坏前端显示连续性的前提下，避免 `output_index` 错位

#### E. tool binary output / image data URI 处理

本地位置:

- `backend/open_webui/utils/middleware.py:1005`
- `backend/open_webui/utils/middleware.py:4218`
- `backend/open_webui/utils/misc.py:138`

upstream 价值:

- 工具可以返回图片等 binary 内容
- 对 LLM 来说应作为 `input_image`
- 对前端来说不应把大段 base64 直接塞进渲染 output

本地建议:

1. 在 `process_tool_result()` 里补上 upstream 的两类逻辑:
   - 如果 tool result 本身就是 `data:image/...`
   - 如果 embed/tool result 是 `(html_or_location, result_context)` 这种二元结构
2. 在构造 `function_call_output` 时:
   - 面向 LLM: 把 data URI 图片塞进 `output` 的 `input_image`
   - 面向前端: 仅保留可展示的 `files`
3. 在发给前端的 `output` 上剥离 `input_image`
   - 避免巨大 base64 数据进入前端 DOM/状态树

这部分要和你当前图片本地化逻辑共存，不能覆盖。

### 4.2 可选回移点

#### F. tool embed 的结果上下文

本地位置:

- `backend/open_webui/utils/middleware.py:1005`

upstream 价值:

- 工具返回 HTML embed 时，不只展示 iframe
- 还可以给 LLM 一份附加的文字/结构化上下文

本地建议:

- 如果工具返回:
  - `(html_content, result_context)`
  - 或 `(location, result_context)`
- 则:
  - embed 继续显示给用户
  - `result_context` 作为给模型看的实际 tool result

这比只给“UI 已显示”提示更强。

### 4.3 第一批明确不做的事

- 不把 Responses API 逻辑并回 `backend/open_webui/routers/openai.py`
- 不删除 `backend/open_webui/routers/response.py`
- 不删除 `backend/open_webui/utils/openai_responses.py`
- 不使用 upstream 的整文件替换当前 `middleware.py`

---

## 5. 第二批: 前端 Markdown / details 渲染增强

目标:

- 保持现有主 response 风格
- 只增强 tool/reasoning/details 的组织和可读性
- 不替换 `ResponseMessage.svelte` 的整体设计

### 5.1 必回移点

#### A. 连续 details 分组显示

本地位置:

- `src/lib/components/chat/Messages/Markdown/MarkdownTokens.svelte:1`

upstream 增量文件:

- `src/lib/components/chat/Messages/Markdown/ConsecutiveDetailsGroup.svelte`

upstream 价值:

- 连续出现的 `tool_calls / reasoning / code_interpreter` 不再一个一个零碎折叠
- 可以聚合成一组，阅读成本低很多

本地建议:

1. 保留你现有 `MarkdownTokens.svelte` 主结构
2. 只吸收 upstream 的三个点:
   - `GROUPABLE_DETAIL_TYPES`
   - `getDisplayTokens()`
   - `detail_group` 分支渲染
3. 新增一个本地组件:
   - `src/lib/components/chat/Messages/Markdown/ConsecutiveDetailsGroup.svelte`

注意:

- 这里只增强 details 的组织方式
- 不动你主消息正文的排版

#### B. tool embed 在折叠组外可见

本地位置:

- `src/lib/components/chat/Messages/Markdown/MarkdownTokens.svelte`

upstream 价值:

- tool 调用返回的 rich embed 不必等用户展开 details 才能看到
- 对图表、可视化结果更友好

本地建议:

- 在 `ConsecutiveDetailsGroup.svelte` 里吸收 upstream 对 `embeds` 的抽取逻辑
- 让 embed 继续显示在组外部
- 但外观样式依旧遵循你当前页面风格

#### C. `:::writing` 等 colon fence block

本地位置:

- `src/lib/components/chat/Messages/Markdown.svelte:1`
- `src/lib/components/chat/Messages/Markdown/MarkdownTokens.svelte:1`
- `src/lib/utils/marked/*`

upstream 增量文件:

- `src/lib/utils/marked/colon-fence-extension.ts`
- `src/lib/components/chat/Messages/Markdown/ColonFenceBlock.svelte`

upstream 价值:

- 支持新模型常见的:
  - `:::writing`
  - `:::code_execution`
  - `:::search_results`
- 这类结构化块比普通段落更容易识别

本地建议:

1. 在 `Markdown.svelte` 中注册 `colon-fence-extension`
2. 在 `MarkdownTokens.svelte` 中增加 `token.type === 'colonFence'` 分支
3. 新增:
   - `src/lib/components/chat/Messages/Markdown/ColonFenceBlock.svelte`
   - `src/lib/utils/marked/colon-fence-extension.ts`

注意:

- 这是 parser/render 层增强
- 不会覆盖你的 response message 主容器设计

### 5.2 第二批明确不做的事

- 不整文件替换 `src/lib/components/chat/Messages/ResponseMessage.svelte`
- 不回收 upstream 的 feedback / regenerate / evaluation 流程
- 不改变你现在的耗时、价格、Instant 展示逻辑

---

## 6. 第三批: 安全与访问控制修正

目标:

- 只吸收与当前分叉仍相关的修正
- 不把已经删除的模块重新带回来

### 6.1 优先候选

#### A. `bypass_filter` 不再暴露为可传参入口

本地位置:

- `backend/open_webui/routers/openai.py:670`
- `backend/open_webui/routers/ollama.py:1311`
- `backend/open_webui/utils/chat.py:163`

问题:

- 当前 `openai.py` / `ollama.py` 仍把 `bypass_filter` 暴露为 route 参数
- upstream 已改成只从 `request.state.bypass_filter` 读取

本地建议:

1. 在 `backend/open_webui/utils/chat.py` 中设置:
   - `request.state.bypass_filter = bypass_filter`
2. 在 `backend/open_webui/routers/openai.py` 中删掉 route 参数读取
3. 在 `backend/open_webui/routers/ollama.py` 中同步删掉 route 参数读取

这是当前最值得先吃掉的访问控制修正。

#### B. 后端代理转发认证信息的对齐

本地位置:

- `backend/open_webui/routers/openai.py:162`
- `backend/open_webui/utils/tools.py`
- `backend/open_webui/routers/terminals.py`
- `backend/open_webui/routers/configs.py`

upstream 价值:

- 对 `session / system_oauth / cookie` 转发更完整
- 某些依赖 cookie/auth header 的后端模型列表和工具服务会更稳

本地建议:

- 逐项核对 `get_headers_and_cookies()` 与终端/工具代理链路
- 只回移与当前部署方式匹配的认证转发逻辑
- `azure_ad / microsoft_entra_id` 仅在你们需要时再加

#### C. 终端服务校验与策略保存走后端代理

本地位置:

- `backend/open_webui/routers/configs.py`
- `backend/open_webui/routers/terminals.py`
- `src/lib/apis/configs/index.ts`

upstream 价值:

- 避免浏览器直接暴露 API key
- 同时规避 CORS 和 in-cluster 访问失败

本地建议:

- 如果你们会继续用 admin-configured terminal server，这块值得单独回移
- 如果终端能力不是当前重点，可以排到第三批后半段

### 6.2 低优先级或按需处理

- admin model visibility 修正
- tool/tool-valve access control 细节修正
- forwarded IP / trusted header 类部署项

这些需要结合你们当前部署环境决定，不建议现在直接照抄。

---

## 7. 建议执行顺序

### 第一步

先处理 Responses API 稳定性:

1. `response_id`
2. `previous_response_id`
3. tool re-invocation 去重
4. `prior_output` / `full_output`
5. tool binary output

### 第二步

处理 Markdown/details 增强:

1. `ConsecutiveDetailsGroup`
2. `detail_group` 逻辑
3. tool embed 外显
4. `colon-fence-extension`
5. `ColonFenceBlock`

### 第三步

处理访问控制:

1. `bypass_filter` 改为 `request.state`
2. OpenAI/Ollama 路由同步
3. 认证转发补齐
4. 终端服务后端代理校验

---

## 8. 一句话结论

本地现在最该做的不是“升级到 upstream 的代码形态”，而是:

**在保持你现有独立 response 架构、Instant 展示风格、产品删减方向不变的前提下，回移 upstream 在 Responses API 边界处理和 details 渲染上的成熟修正。**
