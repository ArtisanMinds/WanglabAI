# @deepseek-ai/dsh-client-ui-attachment

[English](README.md) | 中文

对话 UI 的动态附件呈现插件。它通过 `ctx.slots.inject` 等待 conversation 包声明 `conversation.input.attachments` 与 `conversation.message.images`，随后注册输入框附件栏、对话拖放目标、聊天历史图片画廊和原图灯箱。conversation slot 持有方提供附件数据、图片加载、预览与移除回调及其命名空间翻译器；呈现组件保持纯 props，且不从包入口导出。

## 附件栏

`AttachmentRail` 将待发送草稿图片渲染为固定 64px（16px 圆角）的缩略图，将上传文件渲染为高 64px（8px 圆角）的卡片，宽度不超过 240px 或附件栏宽度。文件卡片展示共享的文件类别图标、省略显示的文件名，以及本地化的无扩展名标签或大写扩展名。预览回调打开对话的 Workspace 查看器；始终可见的移除控件只解除草稿引用，不删除已上传的文件内容。提交接纳期间禁止移除，但仍可预览。图片缩略图保留原图预览和悬停或聚焦时显示的移除控件；粗指针设备始终显示该控件。[输入框文件卡片决策](../../../.agents/notes/implemented/feature/2026-09-08-composer-file-cards.md)说明引用持久化与序列化。

附件栏使用一条隐藏滚动条的横向滚动行。两端圆形箭头按视口宽度翻页，保留 64px 上下文且行程下限为 200px，默认平滑滚动，`prefers-reduced-motion: reduce` 下瞬时完成。滚动、条目数量变化和 ResizeObserver 更新箭头显隐，侧栏与面板调整宽度也包含在内。非 passive 滚轮监听器消费纵向位移，将其转为最多 60px 的横向移动，并保留对角平移的横向意图；纯横向平移保持原生行为。新增附件展示栏尾，移除保留当前位置，已有草稿重新挂载时从栏首开始。持有方仅在存在附件时渲染附件栏。

## 消息图片与灯箱

`MessageImage` 渲染一张持久化历史图片，经持有方的 `ImageLoader` 加载会话授权 URL；加载失败渲染显式重试按钮，加载完成后单击打开 `ImageLightbox`（加载中的点击被忽略）。尺寸规则对齐 DeepSeek Chat：一条消息仅有的一张图（`variant="single"`）长边 240px、展示宽高比钳制在 [0.25, 4] 之间——超出部分由 `object-fit: cover` 裁切，特别高的图锚定顶部、特别宽的图锚定左侧——且从不放大超过原始尺寸；多图中的一张（`variant="tile"`）为固定 64px 方块。`ImageGallery` 将一条消息的图片包为一个对齐的可换行弹性分组（用户消息 `end`，助手消息 `start`），按图片数量选择 variant，空列表不渲染。`ImageLightbox` 是文档级模态预览，铺在共享的对话框遮罩上（`--dsw-alias-bg-mask-1` 加 `--dsw-mask-blur`，画在独立图层上，模糊不会波及预览图本身），按 Escape、按下遮罩或点关闭按钮均可关闭，卸载时将焦点还给打开者。

## 拖放遮罩

`DropOverlay` 在已定位的对话拖放区域展示插画、标题与可接受文件的上限。输入框监听器绑定最近的 `data-conversation-drop-target`，忽略已处理事件和 Workspace 面板；遮罩以绝对定位 portal 渲染，不接收指针事件。系统文件拖入后又拖回桌面时，清除遮罩且不创建上传：文档退出、Escape、失焦、指针返回，以及连续一秒未收到拖拽事件都会释放状态，不依赖页面内的 `dragend`。旁边的 Workspace 上传仍可用，且不会变成输入框附件。[嵌入式对话状态决策](../../../.agents/notes/implemented/bug-fix/2026-09-12-embedded-conversation-state.md)说明路由与取消策略。

粘贴文本卡片展示摘要、行数和输入框持有方提供的“按文本粘贴”操作，展示元数据不保留整段原文。字节进度和单独重试由[对话上传队列](../ui-conversation/README.md)负责。

## 模型体验

无，因为该插件只渲染由对话 UI 提供的附件状态，不贡献模型可见输入。

#### KV Cache 影响

无；该包既不组装也不发送提供方请求。

## 已知限制与暂缓事项

- **灯箱无缩放与下载** — 预览仅以适配视口的尺寸渲染原图。
- **灯箱不锁定焦点** — 它设置 `aria-modal` 并在关闭时归还焦点，但 Tab 仍可移动到背后的页面。
