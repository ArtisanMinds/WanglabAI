# 0.8.0 渲染与性能方案复核

2026-10-05 对本地 subproject 和当前集成实现进行只读复核。本次发布仍以恢复原有界面行为、完成 DSH 兼容迁移为范围；以下候选方案不代表已经上线。

## 当前职责

OpenWebUI 负责账号、聊天目录、设置、模型管理和页面外壳。`DshSurface.svelte` 挂载常驻 iframe；DSH 的 `AssistantMarkdown` 和 `MarkdownText` 负责对话正文、公式、代码和表格。OpenWebUI 的旧 Markdown 组件不再为同一条 DSH 回复做第二次渲染。Executor / OpenTerminal 负责隔离的文件、终端和文档转换。

DSH 由 0.1.0-rc.10 升级到 0.2.1-alpha.1，更新范围包含会话引擎及嵌入式会话组件，并非只有后端。上游组件变化需要保留 WangH 原有的 Chat/Work、左侧刻度、编辑、附件、自动渲染和磨砂样式适配。具体职责见 [对话链路审查](CONVERSATION_CHAIN_AUDIT_0.8.0.md)。

## 已采用的方案

| 方案 | 当前实现 | 作用与边界 |
| --- | --- | --- |
| 常驻会话组件、取消旧请求 | `src/lib/components/chat/DshSurface.svelte` | 切换会话时重新绑定；通过 AbortController 和代次校验阻止旧结果覆盖新会话 |
| 历史分页、虚拟刻度、拖动调度 | `wangh/dsh/packages/client/ui-chat/src/client/chat/TurnNavigator.tsx`、`use-chat-viewport.ts` | 减少长会话节点和拖动期间的滚动校正；保留左侧位置与原有悬浮刻度长度 |
| 增量 Markdown | `wangh/dsh/packages/client/ui-primitives/src/markdown/MarkdownText.tsx`、`markdown/parse.ts` | 固定已完成前缀，仅重解析流式末尾；使用 GFM 与数学语法解析 |
| 公式与按需高亮 | `wangh/dsh/packages/client/ui-primitives/src/markdown/katex.tsx`、`highlight.ts`、`useViewportHighlighting.ts` | KaTeX 输出 HTML 和 MathML、支持 mhchem、保留公式源码；高亮按语言及可见范围加载 |
| LaTeX 文档预览 | `wangh/dsh/packages/client/ui-primitives/src/markdown/document-preview.ts` | 共用 Worker、有界缓存和取消；仅对已完成且受大小限制的内容预览 |
| 公式、表格复制 | `wangh/dsh/packages/client/ui-chat/src/client/message-copy.ts`、`message-copy-markdown.ts`；`ui-primitives/src/clipboard-html.ts`、`markdown/table-export.ts` | 共用 Markdown、HTML / MathML 和纯文本导出；表格提供 CSV / TSV，不新增并行复制插件 |
| 目录合并请求与成功缓存 | `backend/open_webui/utils/dsh_workspace_cache.py` | 同一路径并发合并，1.5 秒 TTL、512 条上限；写入失效也阻止旧的在途结果重新进入缓存 |

Windows Word 各版本对剪贴板 MathML 的处理仍有差别，当前实现不能代替实际 Word 版本验证。KaTeX 公式展示与完整 LaTeX 文档预览是两个用途；不能将两者一起强制运行于每个流式片段。当前虚拟化主要用于回合导航轨道，正文仍采用稳定的 keyed rows，不能宣称整段历史正文已全面虚拟化。

## 值得进一步采用的增量

1. **优先：一次请求多个展开目录。** `subproject/plugin/DSH-better-sidebar/src/client/FileTree.tsx` 将根目录和展开目录合成一次 `fs.trees` 请求。当前 `ui-sidebar-files/src/client/face.ts` 按目录调用 `workspaceFiles.list`，`directory-node.ts` 的刷新逐层等待。已有同路径缓存不等于多目录批量读取；这一增量最适合高延迟、多展开目录的情况。迁移需保留用户隔离、观察、取消、失效和旧响应检查，不能直接替换整套文件树。
2. **按性能数据决定：合并待解析任务。** `subproject/opencode/packages/session-ui/src/components/markdown-worker-queue.ts` 与 `markdown.worker.ts` 按键只保留最新任务，配合 `markdown-cache.tsx` 的有界缓存。DSH 已有增量解析和预览 Worker；只有发现排队重算时才移植队列策略，避免增加 Worker 和第二份缓存。
3. **保持现有公式链路，改进具体兼容案例。** OpenWebUI 和 `dsh-message-copy-enhance` 的公式源码恢复、MathML 复制思路已整合到当前入口。进一步改进应围绕可复现公式、Word 粘贴和预览排版进行，不再安装重复的复制或公式渲染器。

## Codex 示例的可验证范围

本地 `subproject/codex/codex-rs/tui/src/markdown_render/math.rs` 和 `math/render.rs` 实现的是终端 Unicode 数学布局，支持有限 TeX 子集和大小上限。它不是浏览器的 KaTeX / MathML 引擎，不适合直接替换当前网页公式组件。

本地开源仓库没有提供截图中 Codex 桌面应用的公式或 Excel 预览实现，因此不能声称已找到、复制或验证那套界面源码。可以参考其展示效果，但应使用当前可验证的浏览器实现来达到相同目标。

## 不采用的重复实现

- 不为 DSH 回复再套 OpenWebUI Markdown，也不并装 MathJax 形成第二套公式渲染。
- 不同时启用内置复制和 Message Copy Enhance 的两套事件处理。
- 不整体换回旧刻度或插件侧栏；保留新版加载机制以及 WangH 原有位置和样式。
- 不引入无限期目录缓存或逐气泡轮询。
