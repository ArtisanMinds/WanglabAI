---
description: "dsh Web 客户端右侧 Sidebar 的文件树 tab 类型：通过网络逐层列出会话工作区根目录，按资源地址把文件打开到 Sidebar。"
kind: "package-reference"
---

# @deepseek-ai/dsh-client-ui-sidebar-files

[English](README.md) | 中文

## 概述

浏览 Session 的工作区目录树，并在 Sidebar 预览中打开文件。根目录与已展开目录通过直接子项监听自动刷新，手动重新读取仍可用。该 tab 从引导页进入，不认领资源地址。

嵌入文件树显示绑定文件夹名称或本地化的默认工作区标题，不显示私有存储目录。同一文件夹中的对话浏览共享文件。移动活动对话会刷新 Files，不替换其 Session、输入或历史。

## 目录

- [注册了什么](#what-it-registers)
- [树](#the-tree)
- [模型体验](#model-experience)
- [已知限制与暂缓事项](#known-limitations-and-deferred-work)
- [开发备注](#dev-note)

-----

<a id="what-it-registers"></a>
## 注册了什么

命令 `workspace.files` 在焦点分栏内打开或聚焦文件页；从聊天区触发时使用当前会话的活动停靠分栏。文件页替换开始页，同一分栏内重复打开仍保留一个文件页。桌面默认键为 Mod+P。开始页入口显示有效快捷键；Windows 和 macOS Web 使用[快捷键服务的平台默认值](../shortcuts/README.zh.md)；Linux Web 默认不绑定此命令。

- **类型**：`ctx.sidebarRightTabs.register(...)`，kind 为 `files`，id 为 `@deepseek-ai/dsh-client-ui-sidebar-files`，档位 `builtin`，没有 patterns，另有一个打开该类型的引导页入口（order 10，标题与描述取自 `sidebarFiles` 命名空间，图标为黄色文件夹）。
- **正文**：以该 id 为键的 `sidebar.right.pane.tab` slot：strip 下的一行标题行，然后是树。非嵌入模式下，共享的 [`PathLabel`](../ui-primitives/README.zh.md#component-catalog) 显示根路径，目录使用弱化颜色，最后一段使用主色。路径过长时保留尾部字符并在左侧渐隐；悬停显示完整路径。重新读取控件和 Session 作用域的 `sidebar.right.tab.files.actions` 列表位于右端，并通过 `absolutePath` 传入当前显示的根目录；[`ui-open-in-app`](../ui-open-in-app/README.zh.md) 在此提供工作区目录打开按钮。
- **标签页标题**：以该 id 为键的 `sidebar.right.pane.tab.title` slot：类型标签前的一枚 16px 共享 `IconFolderCloseRegular` 图标，使用 Workspace 树的主题色。

`src/client/` 下的源文件：`definition.tsx`（类型是什么）、`store.ts`（它保存什么）、`face.ts`（Remote 读取与监听）、`directory-node.ts`（打开的目录及其生命周期）、`FilesBody.tsx`（它画什么，含排序与失败行两个辅助函数）、`FilesTitle.tsx`（标签页标题）、`locales.ts`（它说什么）、`index.ts`（接线）。

<a id="the-tree"></a>
## 树

嵌入 WanglabAI 通过已有 BFF 和 Executor 提供按账户与对话归属的上传、嵌套目录创建、重命名、回收站、下载与按需文件比较。默认对话根与绑定文件夹均可上传；绑定缺失或已变更时，共享 Menu 显示本地化拒绝原因。切换工作区取消排队的上传，成功编辑使目录缓存失效。手动比较是按账户与对话保存的有界浏览器记录，不进入模型上下文。

标题栏的文件改动入口切换目录树与历史记录和文件比较视图。改动记录、比较文件和最右侧的返回按钮位于同一行；返回时恢复原有目录树和滚动位置。记录合并等价的绝对与相对路径，突出文件名，并在列表和差异标题中使用 host 已确认的当前文件夹名称及已加载的目录标题。未知来源使用本地化回退名称，不显示私有存储前缀或标识。显示标签不替换文件地址；打开当前文件沿用原生预览和编辑路径。

比较通过共享 Menu 选择当前文件夹中的文件。选择框、菜单和结果的标签相对于该文件夹，不重复文件夹名称，保留实际子目录；读取使用原地址。长标签根据可用宽度在中间显示省略号，保留开头以及包含扩展名的文件名末尾。共享 Tooltip 在悬停和键盘聚焦时显示完整相对名称，无障碍标签也保留完整名称。已加载条目及其明确的原路径别名确定归属；未加载的历史目标仅在已确认的当前文件夹根目录或目录别名内提供。仅凭不可变的 Session cwd 不能确定嵌入文件夹归属。重命名更新显示名称并保留已确认的文件夹根目录；不完整的 catalog 保留当前绑定中已确认的名称和根目录，直到绑定发生变更。表单支持 Enter 提交、忽略空白和取消；更改选择或离开视图会中止进行中的请求。

历史记录区分手动保存、成功的直接模型操作和 PTC 模型操作。视图打开时响应相关的工具完成事件和浏览器存储变更；关闭后不额外订阅历史或存储，也不因流式文本扫描历史。现有重新读取按钮和重新打开视图也会读取手动记录；同一文档其他分栏的保存可通过这两种操作显示。未保留差异元数据的 PTC 记录仍可打开文件，并如实提示差异不可用，与明确记录的大小或计算限制分别展示。

大文件中的手动小改动按三行上下文片段保存：单条序列化记录限 64 KiB，最近 20 条合计限 256 KiB，差异计算限 200 万输入字符、256 行编辑和 25 ms。比较使用编辑器捕获的保存前文本，不从当前文件重建旧版本。

树保留 `useSessions().byId[sessionId].cwd` 中的会话工作目录作为根。`/` 和 Windows 盘根等文件系统根路径均有效。每一层拥有绝对路径键；普通子项由父路径以 `/` 拼上条目名，共享条目则从不变的根解析明确的工作区相对地址。目录列举使用 `@deepseek-ai/dsh-api-workspace-files` 的 `remote.workspaceFiles.list(sessionId, absolutePath)`；适配器保留条目地址、显示名称、原绝对路径与截断标志。行序为目录优先，其后按自然序、不分大小写的名称排列；dotfiles 与其他条目一样显示。

前台对话成功打开后，其 Files 标题通过已有目录缓存准备根目录的直接子项，停靠面板折叠时也会准备。准备过程不建立监听、不读取后代；切换前台或文件夹作用域会取消其在途读取。正文接管同一份树状态，保留展开项与滚动位置，再建立普通目录监听，并在监听就绪后核对列举结果。已经启动的正文继续管理其原有读取。

| 条目类型 | 行 |
|---|---|
| `directory` | 切换展开与折叠；再次打开时重新列举，并恢复仍存在的已展开后代。折叠期间保留已显示条目的缓存。 |
| `file` | 经 `useTabInfo().tab.actions.openResource` 打开 `dsh-resource://file/session/<sessionId>/<encoded path relative to the root>`，地址由 `@deepseek-ai/dsh-util-workspace-path` 的 `fileAddressFor` 从条目的绝对路径与树的根生成，落在该 tab 自己的 pane 里。 |
| `other` | 灰显且不可点击，从而完整呈现目录内容。 |

文件与文件夹行在悬停或键盘聚焦时显示 `@` 操作，捕获当前 Session 输入选区，并通过已有的 `slash/input-insert-reference` 事件插入带修订守卫的引用；共享条目引用原绝对路径，并保留显示名称。文件夹引用保留尾部斜杠和文件夹样式。路径缺失或输入不可用时显示本地化拒绝原因。

被端点条目上限截断的层以一条标记收尾；空层如实说明；失败的层按错误码各显示一行（`workspace-file/not-found`、`outside-workspace`、`not-directory`），其他情况显示传输层自己的消息。重新读取并发刷新根与当前展开中的层，读取期间保留显示条目；每个新展开目录仍在监听就绪后开始首次列举，祖先被移除时会取消后代的在途读取；读取期间刷新按钮显示共享进度图标和 `aria-busy`，失败也通过共享 Toast 呈现。折叠的层在下次打开时重新拉取。没有工作目录的会话只显示一行说明，而不是树。

状态保存在类型自己的存储里，按 tab id 分桶：`root`、`levels`（每个绝对路径的 loading / ready / failed）、`expanded`、`autoRefresh` 与 `scrollTop`——滚动期间偏移由正文自己记录，卸载时一次性写入。存储比 body 活得久，切到其他侧栏 tab 再切回来时树带着已加载的层重新挂载，滚动位置也随之恢复。owner 的 `signal` 终结一个桶：中止时忘掉该 tab，其后才结算的列表与卸载时的偏移提交都什么也不写。

每个打开的 `DirectoryNode` 在 Tab 生命周期内持有自己的目标监听；折叠关闭该节点及其不可见后代。祖先恢复期间的展开状态变化会更新存储和待恢复节点，后代恢复时遵循最新展开偏好。自动刷新默认开启；独立开关暂时隐藏，状态、文案、样式与切换逻辑保留。目录读取期间或收尾时收到的变化仍会留待下一次刷新。

嵌入文件夹绑定变更会终止旧目录节点并清除缓存层，再在相同树根与 Tab 生命周期下列出新作用域。旧作用域的延迟响应无法恢复其条目。文件夹目录中的重命名仅更新标签，不改变作用域；对话标题变更保留共享目录键与已展开后代。

<a id="model-experience"></a>
## 模型体验

无，因为本包在浏览器里绘制工作区文件树，不注册任何面向模型的内容。

#### KV Cache 影响

无；目录列表经 Remote 传输，不会组装模型请求。

## 已知限制与暂缓事项

<a id="known-limitations-and-deferred-work"></a>
- **导航。**没有搜索、产物过滤或当前文件高亮。
- **只有一个根。**树展示一个 Session 作用域的视图，不能浏览到它之上。嵌入共享条目仍限于账户当前文件夹成员关系。

<a id="dev-note"></a>
### 开发备注

<details>
<summary>维护者工作上下文——点击展开</summary>

无。

页面刷新快捷键通过常规目录读取器刷新聚焦的文件树。重新读取控件在悬停和键盘聚焦时显示有效绑定。

</details>
