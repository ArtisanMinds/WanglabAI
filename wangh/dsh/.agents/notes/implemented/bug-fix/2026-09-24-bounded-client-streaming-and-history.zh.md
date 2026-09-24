# Agent Note: 有界的客户端流处理与按轮次加载历史

Status: implemented

[English](2026-09-24-bounded-client-streaming-and-history.md) | 中文

## 问题

长对话同时涉及工具提示布局、频繁的嵌套工具更新、历史分页和取消操作。多余的布局读取和对象替换会放大渲染开销。取消后的流可能保留待交付帧，已完成的远程命令可能保留取消监听器。固定消息数分页可能截断轮次，即使稍微扩大范围就能包含该轮的开头。

## 决策

WangH 选择性适配上游 DSH 修复，保留自身 HTTP/WebSocket 载体和会话持久化。当前内置版本没有上游的新双工网关及在线插件管理器。

[Tooltip](../../../../packages/client/ui-primitives/src/Tooltip.tsx) 适配上游的[尺寸观察](https://github.com/deepseek-ai/deepseek-harness/commit/c92d5ebe18)：打开时读取锚点，等待 `ResizeObserver` 提供气泡尺寸后定位并显示。保留 WangH 的侧边放置、视口限位、所属文档传送和关闭行为。嵌套提示隐藏外层提示。共用 jsdom 观察器测试适配也来自上游，几何测试自行控制尺寸回调。

[工具 Definition](../../../../packages/client/ui-conversation/src/client/conversation-nodes/tool.ts) 适配上游的[批量发布](https://github.com/deepseek-ai/deepseek-harness/commit/b2817d77fb)。Code Dispatch 更新按动画帧合并，根调用和最终结果立即发布。未变化的投影保留对象引用。

[历史 API](../../../../packages/host/apiproxy/README.md) 和[客户端运行时](../../../../packages/client/runtime/README.md) 适配上游的[轮次窗口](https://github.com/deepseek-ai/deepseek-harness/commit/50ba2c8bb2)。普通对话和子代理记录均以至少 50 条消息、两个轮次为目标，受 500 条消息上限和已有历史范围约束。消息来源保持连续，单轮过长时可在硬上限处跨页，重连会使未完成的分页响应失效。二分查找定位向前分页的序号边界，避免复制整份日志。

上游的[取消记录保留限制](https://github.com/deepseek-ai/deepseek-harness/commit/4cfd292a7b) 针对双工实现复用未完成取消 Promise 的问题。WangH 的[浏览器载体](../../../../packages/client/connection/README.md) 和 Host 队列原本就只保留一个流读取等待项。取消会清空待交付缓冲并释放等待项和监听器，普通关闭仍交付已收到的帧。持久事件与 Agent 执行独立于传输订阅的取消。

上游的[插件安装时限](https://github.com/deepseek-ai/deepseek-harness/commit/ccaa0dc11c) 针对在线插件管理器。WangH CLI 继承交互式标准输入输出，上游同样将其排除在静默超时之外。现有 subprocess 提供方负责进程树终止。部署使用的[远程执行器适配](../../../../../runtime/wanglab-executor-subprocess.mjs) 还会在命令完成 Promise 结算时移除取消监听器，涵盖失败和取消。

[Markdown 解析器](../../../../packages/client/ui-primitives/src/markdown/parse.ts) 在既有解析过程中标记已闭合的 `math` 代码围栏，渲染器可在回复结束前排版该公式，不重写源码偏移。复用缓存的原生 KaTeX DOM、MathML、`mhchem`、安全命令策略、透明背景和溢出样式，仍只有一套公式渲染。

## 考虑过的替代方案

**升级整份 DSH。** 新网关、会话控制器和插件管理器采用不同的传输及生命周期约定。这些定向修复不需要替换 WangH 的鉴权、计费和持久化集成。

**复制另一套 Markdown 渲染器，或解析前改写全文。** OpenWebUI 与 DEEIX 有可借鉴的渲染方式，但第二套渲染器会重复工作，改写源码可能破坏代码编辑偏移。现有 KaTeX 配合解析器确认闭合即可解决已观察到的显示延迟。

**固定每页 50 条消息。** 初始负载较小，但可能缺失轮次开头。500 条消息硬上限约束了扩大的页面，并尽可能保留完整轮次。

## 影响

工具集中更新时减少发布次数，提示尺寸计算避免写入后立即强制读取布局。历史页可能比以前更大，特别长的单轮仍可跨页。取消会丢弃临时交付帧，因此重连需要重放权威历史。子进程回收遵循既有进程归属规则，不给交互式安装增加超时。

## 验证

定向测试覆盖提示尺寸观察、嵌套关闭、子调用批量发布、连续分页和上限、重连竞态、缓冲取消、监听器释放及流式公式围栏。子进程测试覆盖进程树回收；远程执行器测试覆盖连续成功命令、启动失败和取消。无需模型密钥的浏览器回放使用组装后的客户端验证公式输出和历史加载。既有且无关的 GUI 快照差异在回归报告中单独保留。
