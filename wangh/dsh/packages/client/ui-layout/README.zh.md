# @deepseek-ai/dsh-client-ui-layout

[English](README.md) | 中文

外壳插件：三栏 AppFrame 加 `ctx.layout` 面板几何服务；它注册到运行时拥有的 `root` slot，并声明 `sidebar`、`conversation`、`details` 和 `conversation.empty`。拖动 Details 会直接重排对话区。独立模式的宽度范围为 320px 至 1280px，并使用让步链；嵌入式 Details 可以填满容器。关闭的独立侧边栏保留 56px 控制栏，嵌入模式则移除重复的侧边栏轨道。该包还提供主题呈现器：它消费解析后的 `ctx.theme` 快照，并将其投影到 document（用 `html { color-scheme }` 驱动原生 UA 控件，依据当前配色方案设置 `body[data-ds-dark-theme]`，并将主题的别名 token 设为 body 上的内联变量，同时拥有一个 `<meta name="theme-color">`，其内容随计算后的 body 背景色更新）。在应用调色板和 token 后进行测量，可确保渲染后的背景成为唯一的颜色依据；呈现器在 dispose（资源释放）时会移除其自有的元数据节点，并一并清除其写入的其他全局状态。

AppFrame 保持会话栏挂载，并在打开时渲染详情栏；已连接 Session 通过 `SessionProvider` 渲染。布局 store 是瞬时状态，侧边栏以默认宽度启动，详情栏则保持关闭，且该 store 从不读写 `localStorage`。独立模式的 Hero 和其他未选中状态将详情栏的渲染宽度派生为零，但不会改变存储的宽度偏好。独立模式的 AppFrame 会跨越这些状态保留最后一个非 blank 会话 id：首个会话保持关闭；显式打开详情栏的操作会使用约定默认宽度；返回同一会话时恢复其未改变的宽度；选择不同会话时，详情栏会在绘制前关闭。嵌入式 AppFrame 在切换 Session 时保留显式打开的面板及其宽度偏好，包括草稿目录重新绑定；按会话管理的面板内容跟随所选工作目录。会话 owner share 为空，侧边栏 owner share 只包含 `collapsed` 和 `width`；注册方通过标准钩子获取业务数据，并从各自的 inject 接口获取操作。

嵌入式 Details 可以扩展到整个容器宽度。拖动先挤压对话区；剩余宽度不足 420px 时，Details 填满容器，对话保持挂载但隐藏。Details owner share 提供展开／恢复控件：恢复时为同一个对话保留至少 420px；如果容器放不下两栏的最小宽度，则关闭 Details。文件树和预览继续使用独立的内部分隔条。独立 DSH 保留原有让步链。嵌入式目录所有权见 [Workspace Files 决策](../../../.agents/notes/implemented/architecture/2026-09-05-workspace-files-and-capability-defaults.md)。

`/client` 导出表层包含插件主体（`apply`／`inject`）、`LayoutController` 和四个 owner-share 接口。AppFrame、面板 store 与让步求解器仍属于包内部。

拖动列宽和终端高度时，AppFrame 通过 requestAnimationFrame 更新几何尺寸，在松开指针后才提交一次布局状态。拖动生命周期复用嵌入页面的 `data-sidebar-resizing` 信号，将对话锚定和消息刻度测量暂停到松开后；清理只移除当前框架自己设置的信号。树与预览的内部分隔条使用相同绘制调度，避免每个鼠标事件触发整个对话重新渲染。

## 模型体验

无。布局外壳管理浏览器查看状态；这里没有任何内容进入模型请求。

#### KV Cache 影响

无；该包既不组装也不发送提供方请求。

## 已知限制与暂缓事项

- **面板几何信息是瞬时状态**：重新加载会恢复侧边栏默认值，并使详情栏保持关闭；独立模式切换 Session 同样会关闭详情栏，并忘记拖动后的宽度。嵌入式 Session 切换保留面板几何信息。未选中表面以零宽度渲染详情栏，但不会修改几何信息。
- **渲染宽度可以不同于存储偏好**：独立模式的让步链可以隐藏 Details，嵌入模式的扩展可以隐藏对话；两者均保留挂载状态。消费方应读取计算后的几何信息，不能把存储宽度直接视为实际渲染宽度。
- **挤压重排期间不提供滚动锚定**：布局变化可能移动读者的 viewport。
