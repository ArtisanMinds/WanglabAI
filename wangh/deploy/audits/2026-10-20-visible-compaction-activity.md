# 2026-10-20 压缩运行状态的可见活动指示

用户反馈“正在压缩…可能需要几分钟…”全黑，无法判断是否仍在执行。此前使用静态压缩图标加 TextShimmer；嵌入样式开启 `data-wangh-high-contrast` 时，辅助文字会采用主文字色，黑色流光叠在黑色文字上不能提供可靠的活动反馈。此前只检查动画时间前进，未覆盖该嵌入样式，验证不足。

本次复用 ui-primitives 已有的 `StateDot state="ongoing"` 旋转圆环，在压缩提示行内使用主题活动颜色；保留原有字号、居中、间距和中英等待提示。自动与手动压缩使用同一个组件。减少动态效果时保留静止圆环和文字，压缩结束由终态替换提示。没有增加计时器、网络请求、按钮、动画实现或压缩参数。双语 README 和现有运行态断言同步更新。

发布为 `0.8.0-20261020-030200`，私有证据目录为 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261020-030200/`。以已部署的 `0.8.0-20261020-024500` 为镜像基线，Worker 28,935 个运行时文件中仅替换 ui-chat 的一个浏览器 bundle，保留此前 Host 压缩修复。WebUI 实际构建并保留旧 immutable 资源；运行时配置、持久挂载和内存限制保持一致。工作树 13,112 个生成文件的校验通过；未修改 subproject、version.ms 或 VERSION_NOTES.md。

验证结果：

- `browser-compaction.json`：Chromium 加载产品组件、真实主题及 embedded.css；1280/390/320 宽度、深浅色、高对比度开关、中英文、两档字体共 48 组通过。图标和文字垂直居中、间隔合格、无横向溢出。每组分别捕获动画 250ms/800ms 的圆环画面并比较像素，至少 76 个像素发生明显变化，不再只检查动画存在或时间。减少动态效果、结束后移除运行状态及页面无异常检查通过。该项为隔离组件浏览器验证，不是对生产会话发起压缩。
- `private-gui.log`：全量 GUI 634 个文件通过、1 个失败，10,317 项通过、1 项失败、1 项跳过；失败为既有终端延迟导入测试的 waitFor 超时。`focused-gui.log` 单独复查终端文件，并运行 ChatView、StateDot 组件及样式测试，4 个文件、171 项全部通过。初次全量结果仍保留，不描述为全量通过。
- `private-replay-result.json`：实际执行 `DSH_SNAPSHOT=replay npm run test:web`，仍在已有 context-budget.spec.ts 和 token-meter.spec.ts 测试夹具类型错误处停止，浏览器回放未开始；未刷新样本或关闭检查。
- 进度组件 lint、README 中英配对、`git diff --check`、ui-chat 类型检查与浏览器构建通过。实际候选镜像的完整文件 SHA256、84 个客户端产物/73 个工厂的注册与依赖、隔离 Worker 和 WebUI 启动及会话操作冒烟检查通过。

已沿用用户“直接更新，然后测试”的授权上线。WebUI 与四个 Worker 健康、RestartCount 为 0、OOMKilled 为 false；切换时存在的一个 Executor 的容器 ID、镜像和启动时间保持不变。生产只读检查通过：首页及 13 个入口资源、鉴权、会话列表、模型目录、已有历史读取、WebSocket ping，四个 Worker 的实际新 bundle 均与发布 SHA256 相同。没有修改生产对话或文件。

启动日志中四个 Worker 未见 ERROR/Traceback；WebUI 记录一次 Uvicorn 向已关闭 WebSocket TCPTransport 写入时的异常栈（文本扫描命中 3 行，不代表 3 次异常），未在本次 UI 修复中处理或宣称消除。日志扫描未见 HTTP 5xx 请求记录。完整证据保留在 postdeploy 私有日志和摘要中。
