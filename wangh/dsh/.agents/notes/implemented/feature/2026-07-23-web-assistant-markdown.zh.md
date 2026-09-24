# Agent Note: Web 对话中安全的 assistant Markdown

Status: implemented

[English](2026-07-23-web-assistant-markdown.md) | 中文

## 问题

Web 对话通过会话事件、历史回放与流式累积保留 assistant Markdown 源文本，但其最末端的文本原语会按字面渲染源文本。若修改共享原语，用户消息与 steering（中途引导）消息也会被格式化；若在运行时中解析，则会把呈现状态混入不依赖 React 的会话投影。

## 决策

`@deepseek-ai/dsh-client-ui-primitives` 导出 `MarkdownText`，用作不受信任的 assistant 文本渲染器；`ui-conversation` 仅为 assistant `text` 块选择该渲染器。已完成的历史消息、流式输出尾部与被中断的部分输出已经共用 `AssistantMarkdown`，因此无需更改事件或快照，它们便会采用同一渲染器。用户消息与 steering 消息继续使用 `MessageText`，并保持按字面渲染。

`MarkdownText` 以 `mdast-util-from-markdown` 加 GFM micromark 扩展解析，并经包内自有渲染器渲染 mdast 树，轮次流式输出期间增量解析（[增量 AST 渲染器 Note](../architecture/2026-08-06-web-markdown-incremental-ast-renderer.md) 拥有该机制及其 DOM 一致性约定）。它覆盖 CommonMark 块，以及 GFM 表格、任务列表、删除线与自动链接，且不解析原始 HTML。一个 micromark attention 扩展复用 CommonMark resolver，同时允许至少两个星号组成的连续序列在 Unicode 标点后闭合，前提是其后紧邻 CJK 文本。这一例外涵盖流式输出期间与完成后无空格 CJK 文本中以标点结尾的粗体；单星号强调、紧邻非 CJK 文本的情况、已转义源文本、代码与数学公式仍沿用上游解析行为。围栏代码经共享的 `CodeBlock` 路由；该组件用客户端的 shiki 单例（`--shiki-*` token）高亮已注册语法，否则回退为纯等宽文本。轮次流式输出期间，围栏停留在纯文本分支，以免每收到一个分片就对增长中的围栏重新分词。

视觉间距、表格、链接、引用块、行内代码与代码块外框遵循 deepsuite `@deepseek/md`（`markdown.css` / `code-block.css`），并使用同一套 `--dsw-alias-markdown-*`、`--dsw-font-markdown-*`、`--dsw-alias-border-l*` 与 `--dsw-alias-label-*` token。链接使用 `--dsw-alias-state-business-primary`（deepsuite 的样式表使用 `--dsw-alias-brand-text`，仅在 newDesign 下为蓝色；design-platform 将 brand-text 保持为近黑色，此处不做重新调色）。当单个行内代码 token 完全由绝对 HTTP(S) URL 构成时，其代码外框会包含一个与普通链接相同、可通过键盘聚焦的安全外链锚点；端口、路径与查询文本保持不变，而命令、非完整 URL、其他 scheme 与围栏代码仍不会成为链接。`CodeBlock` 提供语言横幅与复制控件（`复制` / `复制成功`）。完整公式在流式期间和定稿后均通过 KaTeX 排版。`mathCompatibility` 扩展解析器的标准数学节点；未闭合定界符和不受支持的 TeX 保留原始源码。[增量渲染器 Note](../architecture/2026-08-06-web-markdown-incremental-ast-renderer.md) 记录公式闭合、缓存和原生 MathML 渲染机制。引用胶囊、标题锚点、thinking-small markdown 变体，以及自定义 □/☑ 任务标记仍不在范围内；GFM 任务列表继续使用原生复选框。

该依赖在 `ui-primitives` 中显式声明；由于这一纯库由 Web shell 预置，解析器与高亮器会成为初始浏览器 bundle 的一部分。

## 代码保存与划选复制

已完成代码块的编辑通过 [`session.editAssistantText`](../../../../packages/host/apiproxy/README.md)显式修改对话。编辑器保留打开时的原文基线，按解析位置替换围栏，保存失败时保持打开。持久修正引用原回复，使刷新、历史回放和分支保持一致，不制造新的模型回复或重复计费。用户修改后不能重用原提供方签名和响应游标；修正后的消息保留提供方身份，但移除重放元数据。已压缩回复仍可在对话展示中编辑，不会重新加入模型上下文。

划选复制适配采用 MIT 许可的 `dsh-message-copy-enhance` 转换器。一个可释放的复制监听器只转换单条助手消息内的选区。明确的公式源码和文件链接元数据保留 TeX 与引用；完全位于代码内的选区按原文复制。同一选区还为富文本剪贴板提供包含 MathML 的语义化 HTML，去除渲染控件和主题样式。由于 Office 字体对 KaTeX 使用的平行符号码位采用不同字形，MathML 中的范数定界符改用竖直双线，真正的平行算符保留原码位。复制功能不在渲染时扫描对话，也不安装 DOM 变更观察器。

整条回复复制与划选复制共用语义化 HTML 序列化器。整条复制只在点击时定位当前对话的收尾消息；该消息没有正文时使用思考内容。MathML 保留 TeX 注释和明确的数学字体，避免目标段落样式决定数学字形。KaTeX 的带编号公式包含百分比宽度的空白矩阵单元格，Word 会将其当作数学内容；序列化器仅移除这种已识别的布局，将居中公式及右对齐编号放入与文档等宽的无边框 HTML 表格。独立公式使用段落，真正的矩阵和多行公式保留 MathML。不接受 HTML 的客户端获取纯文本源码。Office 版本和文档兼容设置仍可能影响粘贴结果。

表格 CSV 格式和紧凑悬浮操作布局来自 Open WebUI 的 MarkdownTokens 组件适配。Svelte 与 DSH 渲染器共用抽取的导出函数，不独立维护格式转换。DOM 适配处理两种 Markdown 解析器的差异，仅在导出操作时读取单元格，并为 Excel 增加制表符分列及语义化 HTML 剪贴板数据。导出保留 Unicode、引号和单元格换行，将公式开头的文本保留为数据。局部横向滚动及主题变量保持对话宽度和透明表面，不使用尺寸观察器。

KaTeX 接受被 Markdown 转义的星号，并将 `\eqref{...}` 的字面参数以正体括号显示。每个公式单独定义这些宏，兼容生成的推导，不重写已保存源码，也不解析文档标签。其他不受支持的命令继续显示可读源码。

Vite 将样式文件中的资源 URL 生成为相对于样式文件的地址。嵌入宿主可以在需要认证的路径前缀下提供同一 CSS；根路径绝对字体地址会落到宿主应用的兜底页面，导致数学字形使用不兼容的系统字体。JavaScript 与 HTML 资源地址仍使用既有宿主重写。

## 可选文档预览

用户显式偏好可开启已完成文档围栏的预览，默认仍显示源码。支持的代码块也提供局部预览／源码切换。源码始终是复制与编辑的依据，包括复制整条回复时。预览内容不参与剪贴板提取，渲染后的正文不会替换围栏源码。

LaTeX 正文除公式排版外，还需要文档解析。维护中的 unified-latex 解析器将片段转换为 Markdown，再由既有渲染器处理正文与 KaTeX 公式。仅已完成且可见的预览启动加载和转换，并限制为 128,000 字符；失败时展示源码。完整 TeX 编译器需要执行宏包、访问文件系统和独立渲染生命周期，这些不属于此预览的功能。

HTML/SVG 围栏使用独立的不透明沙箱框架，禁止脚本和远程资源。这沿用文件预览的隔离方式，不启用 Markdown 渲染器中的原始 HTML。组件回归覆盖源码复制、偏好变更、转换失败和框架隔离；完整应用的公式场景记录 LaTeX 正文与公式以及原有 Markdown，并在 Chromium 中验证源码复制。

## 不受信任输出策略

assistant 生成的链接目标地址仅限绝对 HTTP、HTTPS 与 mailto URL。HTTP(S) 链接会在新标签页中打开，并带有 `rel="noopener noreferrer"`；相对目标地址与其他协议会渲染为不可导航的文本。Markdown 图片遵循独立的[远程图片策略](2026-07-30-web-remote-markdown-images.md)。由于流水线中未引入 HTML 解析器，原始 HTML 仍是不会生效的源文本。Shiki 输出是由围栏文本生成的静态 span 树（不含脚本或用户 HTML）。

围栏代码与 GFM 表格各自处理横向溢出，因此较长内容无法撑宽对话栏。

## 考虑过的替代方案

**仅在浏览器保存代码修改，或改写原始回复事件。** 仅存浏览器的修改无法在其他页面恢复；改写模型回复事件会丢失原始输出，并可能干扰用量和分支历史。追加式修正保留这些记录，并拒绝并发覆盖。

**将现有的 mdast 与 micromark 开发依赖提升为正式依赖，并维护自定义 React walker。**此方案避免引入新的解析器体系，但产品需要自行负责每种节点映射、GFM 扩展和安全敏感的渲染分支。专用 React 渲染器将这套遍历交由上游维护，同时保留 AST 到 React 的处理路径。*后因新证据被推翻——增量流式解析需要纯字符串封装无法提供的 AST 级输入；该决策由[增量 AST 渲染器 Note](../architecture/2026-08-06-web-markdown-incremental-ast-renderer.md) 拥有。*

**将 `MessageText` 替换为 Markdown 渲染。**这会产生格式化用户提示词与 steering 的副作用。在产品明确选择此行为之前，这些输入仍按字面渲染。

**将 Markdown 解析为会话快照。**这会让 React 节点或呈现层 AST 成为持久的运行时状态，并重新引入最终输出与流式输出之间的模式边界。解析仍留在呈现层的叶节点中。

**通过净化启用原始 HTML。** 原始 HTML 当前没有产品需求，并且会扩大可执行内容边界，因此保持禁用，无需增加净化器依赖。远程图片由后续的[图片策略](2026-07-30-web-remote-markdown-images.md)约束。

**移植 deepsuite 的 Prism `highlight.css` 与 mdast 管线。**外观一致性由 CSS Modules 与共享的 `--dsw-*` token 负责；高亮仍走现有的 shiki 允许列表，使客户端不必引入第二套高亮器或 Prism class 约定。

**为处理 CJK 标点边界而预处理 Markdown 源文本，或在解析后修复文本节点。**源文本重写必须在解析器掌握这些区别之前复现转义、代码、数学公式与定界符规则；文本节点修复则已经丢失部分源文本意图，也无法与已解析的行内节点组合。在分词器边界扩展 attention 可保留上游 resolver，并将差异限制在定界符的适用条件上。

**要求模型输出标准链接，并让 URL 形态的行内代码保持不可交互。**输出指引无法统一已持久化回复与第三方模型回复，而行内代码是将端点标记为字面值的常见方式。仅在行内代码的渲染边界识别完整的绝对 HTTP(S) 值，可在应用现有不受信任链接策略的同时保留代码语义。

## 后果

assistant 回复在流式输出与回放期间都会一致地渲染为语义化 Markdown，而工具卡片、推理行、交互、用户气泡和宿主协议保持不变。每次累积更新后，流式输出只重新解析不稳定的尾部；未完成的 Markdown 可能暂时改变尾部结构，但独立的尾部会限定 React 失效范围，最终事件也不会切换渲染器。URL 形态的行内代码会在不改变其可见字面文本的情况下变得可导航，而采用不安全 scheme 或混有其他内容的代码仍不可交互。代码围栏与工具及详情表层共用同一外框与复制路径。初始 Web shell 包含 Markdown 解析器、GFM 运行时、KaTeX 与 shiki 允许列表；citation、anchor 和 thinking-small 表层仍暂缓。
