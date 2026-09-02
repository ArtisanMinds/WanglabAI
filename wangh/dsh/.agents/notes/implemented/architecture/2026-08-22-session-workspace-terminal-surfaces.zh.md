# Agent Note: 会话 Workspace 与 Terminal 界面

Status: implemented

[English](2026-08-22-session-workspace-terminal-surfaces.md) | 中文

## 问题

Web shell 曾经提供 Workspace、文件与 Terminal 操作，却没有保持三者不同的产品语义。Workspace 是工作开始前选择的对话执行范围；文件需要在对话旁持续提供导航与预览；Terminal 需要位于对话下方、拥有足够横向空间的交互式 PTY，并让生命周期跟随可见标签页。把范围选择和两种工具塞进同一种 details mode 会使一个界面替换另一个界面、允许在执行开始后改绑 Workspace、关闭后仍保留终端连接，也会让窄屏布局把已明确打开的面板让步成不可见的零宽列。

WangH 也不能把宿主路径直接暴露给浏览器。每个目录、文件与终端操作都必须绑定到已认证的 DSH Session 及其由服务端派生的项目根目录。

## 决策

空白对话在输入框旁提供一个 Workspace 范围控件。它默认选择**无工作区**，表示不挂接共享项目；WangH 仍会根据已认证用户与 chat id 派生 `.wangh/chats/<hash>` 对话私有执行根目录，确保文件和命令始终受到范围约束。用户可以在首个 Prompt 前改为选择一个自己拥有的项目。首个 Prompt 被接受后，范围即被锁定；非空对话不再显示改绑控件。打开文件或 Terminal 不会改变该范围。

文件是会话级右侧详情面板的一种模式，可从页头工具菜单或产出文件操作进入。它读取注入文档且已由 Host 验证的绑定，不再重复请求绑定路由，然后通过 Host bridge 浏览目录、创建子目录、把浏览器文件上传到当前目录，并预览有界的 Workspace 文件。宽版面板把查看器放在左侧、文件树放在右侧；紧凑面板改为上下排列，同时保持可独立调宽的对话挂载。Markdown 使用原生渲染器，代码与文本使用 editor 表层，PDF 与图像使用浏览器查看器，PPTX 与 DOCX 转换器仅在打开文件时由嵌入的 WangH 宿主加载，HTML 则使用隔离预览并保留源码查看。首个权威目录列表也会在异步 Session `cwd` 投影完成前提供文件面板根目录，因此目录一旦可见，就能立即创建文件夹并使用浏览器原生文件选择。WangH 网关解析已锁定的会话范围，在 multipart 上传中携带当前 DSH Session 身份，把全部路径限制在服务端派生的根目录内，并通过该用户的执行器执行文件系统操作。工具菜单只列出已经注册真实行为的界面。

Terminal 是一个高度可拖动的独立 `shell.bottom` slot。打开时才延迟导入 xterm 并创建标签页 0。用户执行器最多同时保留四个 PTY，每个 Workspace 内用稳定 slot `0..3` 标识。每个标签页取得一个独立且按 Workspace 约束的确定性 PTY lease，并连接一个 WebSocket。非活动标签页与折叠后的 Dock 都保持挂载，保留 PTY 状态和滚动记录。同一 Workspace 内切换会话会复用其标签页；切换 Workspace 会保留最近使用的 Workspace 标签页，达到四个 PTY 上限时淘汰最久未使用的 Workspace。关闭标签页或淘汰 Workspace 会卸载对应面板并发送幂等 lease delete。因此文件与 Terminal 可以同时显示，不会替换对话记录或彼此替换。

中心区与详情区能够并排时，正常列布局算法继续生效。若它把已明确打开的详情栏让步为零宽，详情栏就改为有边界的右侧覆盖层。该规则同时适用于嵌入模式与独立窄屏，因此一次已接受的打开操作总会产生可见界面。

只要对话界面保持挂载，嵌入宿主就保留同一份常驻 DSH 文档。切换对话时，宿主先取得下一份经 Host 验证的绑定，再把它发给该文档；文档会重绑 Session 并重连传输，而不重建插件图。切换语言或显式重试才会重新加载文档。宿主延迟返回的模型状态不会触发重新加载或重绑：启动后由 DSH 持有模型选择及其目录状态。因此 New Chat 与普通模型选择会保留插件图、模型目录缓存和独立于 Terminal 的 shell 状态，而 Session 投影与文件状态会转向选中的对话。

## 曾考虑的替代方案

**用宿主操作系统打开服务端路径。** 这对远程用户没有意义，也越过了浏览器到服务端的信任边界。

**继续把 Terminal 作为另一种 details mode。** 这会阻止同时进行文件与 Shell 工作，使 PTY 几何空间不合理，并让资源释放依赖无关的详情导航。

**为每个用户创建一个 DSH 进程。** Workspace 与 PTY 隔离应由 Session capability 和 executor 承担，而不是复制 DSH 进程。共享热 worker 可以保留模型 adapter 与 cache，同时用签名 Session 身份约束用户操作。

**把对话私有目录视为始终已选择的 Workspace。** 这会把实现根目录暴露成用户项目，并让未操作的草稿看起来已经绑定。界面把这种状态称为无工作区，WangH 则继续把私有根目录作为执行与安全机制。

## 后果

Prompt 前的控件回答“这个对话是否需要共享已有项目”，右侧面板回答“这个对话可以访问哪些文件”，底部 Dock 回答“该范围中运行着哪些 Shell”。新对话在首个 Prompt 被接受前仍不持久化；选择范围或打开任一工具最多只会物化草稿所需的服务端资源，不会创建 OpenWebUI Chat 或重复 DSH worker。

浏览器只能选择自己拥有的项目 id 和有界的 Terminal slot，不能选择执行器、terminal id、lease 或无限制路径。网关继续负责所有权、路径、lease 与并发校验。文件预览有大小上限，目录列表有条目上限，关闭一个 Terminal 会释放对应 PTY，折叠 Dock 则保留 PTY，同时继续按需保留活跃用户的执行器。

## 测试

客户端测试固定仅在 Prompt 前选择范围、默认无工作区、真实工具菜单、独立布局状态、Terminal 延迟加载、四个稳定 PTY、Dock 折叠、同一 Workspace 内切换会话复用、Workspace LRU 淘汰、高度拖动、socket 与 lease 清理、路径约束、目录创建、`cwd` 投影前的上传可用性、上传并刷新、查看器与文件树顺序、Markdown 渲染、带源码查看的隔离 HTML、关联到当前请求的 DOCX 转换、文件预览和窄屏覆盖几何。浏览器测试固定未操作的草稿不持久化、真实目录创建与 multipart 上传、workspace 目录读取与文件读取、文件与 Terminal 同时显示、PTY cwd、标签页创建与清理，以及模型状态返回时 iframe 保持稳定。后端测试固定会话与项目所有权、对话私有根目录派生、Workspace 越界拒绝、绑定 DSH Session 的 multipart 上传、经 Terminal 执行器执行的目录与文件 RPC、有界 slot 身份、跨 worker lease、大小限制及结构化失败。
