# Agent Note: 经由直接 mdast 渲染器的增量流式 Markdown

Status: implemented

[English](2026-08-06-web-markdown-incremental-ast-renderer.md) | 中文

## Problem

`MarkdownText` 在每次流式发布时都重新解析整个已累积的回复:react-markdown 的纯字符串 API 每次渲染都新建 unified processor,并对全文跑完 micromark → mdast → hast → React,因此每个 chunk 的主线程工作量随回复长度线性增长,整个流的累计成本随之二次增长。既有缓解手段(帧级合并、隔离的流式尾部、围栏 plain 臂)约束的是这份工作跑多频繁、波及多广,从未约束每次重新解析多少文本。修复它需要 AST 级输入——冻结已定型的块、只重新解析源文本尾部——这是纯字符串封装在结构上无法表达的。

## Decision

`MarkdownText` 直接渲染 mdast,并在流式期间增量解析:

- **语法**([parse.ts](../../../../packages/client/ui-primitives/src/markdown/parse.ts))：流式与定稿渲染共用 `parseGfmWithMath`；`extractMarkdownPlainText` 使用不解析公式的 `parseGfm`，在标签中保留 TeX 源码。共用 micromark 扩展确定块边界。公式节点保留原始源码和由解析器确认的闭合状态，使未完成的显示公式能够跨越空行，且不会被当作无关 Markdown 冻结。
- **增量解析**([incremental.ts](../../../../packages/client/ui-primitives/src/markdown/incremental.ts)):CommonMark 块解析按行推进,追加文本只会重塑解析前沿。`IncrementalMarkdownParser` 保留末尾两个块不稳定(最后一块是前沿;倒数第二块是安全裕量),冻结其前的所有块,只从最后一个冻结块的 `position.end.offset` 起重新解析源尾部——用的是解析器自己的偏移量,没有任何自制源扫描。每个源区间在整个流中解析 O(1) 次而非每 chunk 一次;单个巨型块(未闭合围栏)退化为旧的全量重解析成本,不会更差。非追加输入在递增的 generation 下重置状态。
- **渲染**([render.tsx](../../../../packages/client/ui-primitives/src/markdown/render.tsx)、[katex.tsx](../../../../packages/client/ui-primitives/src/markdown/katex.tsx))：对 mdast 节点的一次分派生成语义化 React 元素。冻结块保留源码偏移 key 和缓存元素。经 memo 缓存的公式组件排版完整 TeX，包括化学式，并在无关流式更新时保留生成的标记。只有禁用受信任命令后由 KaTeX 生成的内容进入浏览器 HTML 解析器，原生 MathML 与 SVG 命名空间得以保留。未完成或不受支持的公式以 React 文本形式显示原始源码。

代表性 DOM 由 `tests/fixtures/markdown-dom` 固定。明确的格式调整更新对应快照，重构保持其内容。`tests/markdown-incremental.client.spec.tsx` 检查追加前缀与新挂载渲染的等价性、冻结 DOM 的同一性和重置行为。`tests/markdown-math.client.spec.tsx` 覆盖完整与未完成公式、化学式、TeX 环境、原生命名空间、不可执行的 HTML，以及未变化公式标记的复用。

这推翻了[助手 Markdown Note](../feature/2026-07-23-web-assistant-markdown.md) 中被否决的备选("维护一个自定义 React walker"):增量需求是当时不存在的新证据,walker 的安全敏感分支(URL 白名单、图片策略、惰性 HTML)本就是产品自有函数,而该依赖不再删减自有代码——它阻塞了架构。该 Note 的不可信输出策略与渲染器选型不变。

## Alternatives considered

**保留 react-markdown,把源文本切成逐段 `<ReactMarkdown>` 实例。** 渲染器零自有成本,但每帧对尾部解析两次(边界检测 + 渲染),定稿数学仍要全量重解析,hast 构建与逐渲染 processor 依旧存在,且块跨过冻结边界时会重挂载——元素树无法跨实例缓存。

**用 `mdast-util-to-hast` + `hast-util-to-jsx-runtime` 渲染缓存的 mdast。** 白拿上游节点映射,但每帧保留 hast 中间层,并为一个映射面小、封闭、且已被 fixture 钉死的管线引入两个新直接依赖。

**用 `hast-util-from-html-isomorphic` 解析 KaTeX 输出（rehype-katex 的做法）。** KaTeX 已在禁用受信任命令后生成标记，再引入基于 parse5 的解析器和另一棵 React 树会增加工作量。浏览器原生 HTML 解析可保留 MathML 与 SVG 节点，无需额外解析器依赖。

## Consequences

流式解析工作量跟随不稳定尾部，未变化的公式复用排版结果和 DOM。包内维护 Markdown 节点映射与精简的 KaTeX 包装组件，通过定向快照覆盖生成结果。定义跨越冻结边界的引用式链接和脚注在流式期间可能保持字面文本，定稿时的全文解析负责恢复。半透明代码区域继续使用既有主题 token 和工具栏样式。
