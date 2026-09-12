# @deepseek-ai/dsh-client-ui-permission-presets

[English](README.md) | 中文

面向未来会话的浏览器权限设置。「通用」设置行读取显式暴露的 `permission` Settings 描述符，从 host 的动态 `defaultPreset` enum 中推导选项，并携带描述符的 revision 写入一条 `settings.mutate` 路径操作。它的 observable 经 slot 系统的 `hooks` 格传递，因此 React 钩子由渲染器绑定；推送的失效通知会重新获取描述符。这个值仅在后续会话创建时生效；改变它不会切换当前会话。选择「完全访问」时必须先显式确认风险，该行随后才会写入。 内建名称在渲染时翻译，切换语言会更新已加载选项，不改变保存的预设 ID；自定义名称由服务端提供。

当前会话权限控件已经外置到 composer。本包不会向 Command 菜单添加 `/permission`，也不会装饰 host 命令。

`/client` 导出面为插件本体（`apply`／`inject`）。

## 模型体验

仅通过 Settings 行间接影响未来会话：新会话带着全量值旋钮事件（`permission/preset`、`sandbox/mode`、`approval/policy`）启动；这些事件决定后续工具调用解析到的沙箱模式与审批策略，设置交互本身不添加提示词内容。

#### KV Cache 影响

无直接失效；请求前缀的变化由旋钮消费方自行承担。

## 已知限制与暂缓事项

- **Settings 行仅在 Web 中可用**：非 Web 客户端不会获得这项浏览器贡献。
