# Agent Note: 会话 Workspace 与 Terminal 界面

Status: implemented

[English](2026-08-22-session-workspace-terminal-surfaces.md) | 中文

## 问题

Web shell 曾经提供 Workspace 与 Terminal 操作，却没有保持二者不同的产品语义。Workspace 需要在对话旁持续提供目录导航与文件预览；Terminal 需要位于对话下方、拥有足够横向空间的交互式 PTY，并让生命周期跟随可见 Dock。把两者塞进同一种 details mode 会使一个界面替换另一个界面、关闭后仍保留终端连接，也会让窄屏布局把已明确打开的面板让步成不可见的零宽列。

WangH 也不能把宿主路径直接暴露给浏览器。每个目录、文件与终端操作都必须绑定到已认证的 DSH Session 及其由服务端派生的项目根目录。

## 决策

Workspace 是会话级右侧抽屉。它通过 `host.listDirectory`、`host.createDirectory` 与 `host.readFile` 浏览目录、创建子目录并预览有界文件。WangH gateway 解析 Session 绑定，把全部路径限制在当前对话 Workspace 内，并通过该用户的 executor 执行文件系统操作。产出文件的文件夹按钮和文件路径行都打开同一个抽屉，不再调用服务器操作系统的原生应用。

Terminal 是独立的 `shell.bottom` slot。打开时才延迟导入 xterm、取得一个有作用域的 PTY lease 并连接 WebSocket。关闭 Dock 会卸载终端、关闭 socket，并发送幂等的 lease delete；切换 Session 也会关闭 Dock。因此 Workspace 与 Terminal 可以同时显示，不会替换对话记录或彼此替换。

中心区与详情区能够并排时，正常列布局算法继续生效。若它把已明确打开的详情栏让步为零宽，详情栏就改为有边界的右侧覆盖层。该规则同时适用于嵌入模式与独立窄屏，因此一次已接受的打开操作总会产生可见界面。

## 曾考虑的替代方案

**用宿主操作系统打开服务端路径。** 这对远程用户没有意义，也越过了浏览器到服务端的信任边界。

**继续把 Terminal 作为另一种 details mode。** 这会阻止同时进行文件与 Shell 工作，使 PTY 几何空间不合理，并让资源释放依赖无关的详情导航。

**为每个用户创建一个 DSH 进程。** Workspace 与 PTY 隔离应由 Session capability 和 executor 承担，而不是复制 DSH 进程。共享热 worker 可以保留模型 adapter 与 cache，同时用签名 Session 身份约束用户操作。

## 后果

右侧抽屉现在回答“当前对话 Workspace 里有哪些文件”，底部 Dock 回答“当前 Workspace 中运行的是哪个 Shell”。新对话在首个 Prompt 被接受前仍不持久化；打开任一界面最多只会物化草稿所需的服务端 Workspace 资源，不会创建重复 DSH worker。

浏览器不能选择 executor、terminal id、lease 或无限制路径。gateway 继续负责所有权与路径校验。文件预览有大小上限，目录列表有条目上限，关闭可见 Terminal 会确定性释放 PTY。

## 测试

客户端测试固定独立布局状态、Terminal 延迟加载、socket 与 lease 清理、Session 切换、路径约束、目录创建、文件预览和窄屏覆盖几何。浏览器测试固定产出文件和读取行产生真实 `host.listDirectory` 与 `host.readFile` 请求。后端测试固定 Session 所有权、Workspace 越界拒绝、经 Terminal executor 执行的目录与文件 RPC、大小限制及结构化失败。
