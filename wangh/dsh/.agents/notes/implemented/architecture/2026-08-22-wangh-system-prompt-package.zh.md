# Agent Note: WangH 拥有系统提示词包

Status: implemented

[English](2026-08-22-wangh-system-prompt-package.md) | 中文

## 问题

系统提示词包负责组装 WangH 的模型身份、人设、工具指引、变量和动态运行时上下文。以 `@deepseek-ai/dsh-system-prompt` 发布这一能力，会把 WangH 拥有的模型行为错误归属于上游 DSH 产品，也会让部署中对身份最敏感的包继续使用 WangH 并不拥有的名称。

该包名存在于 workspace 清单、源码导入、Cordis 组合、生成快照、SDK fixture 和锁文件中。只修改包清单会让这些使用方解析到不存在的包，或者让派生产物继续保留旧身份。

## 决策

`packages/core/system-prompt/` 下的包命名为 `@wanglab-ai/wangh-system-prompt`。解析该包的每个源码导入、workspace 依赖、Cordis 配置项、生成 fixture、快照和锁文件条目都使用这个精确名称。固定身份文本为 `You are WangH, an AI working agent.`。持久上下文来源保留精确包 id，浏览器则把该生产方展示为 `WangH`。该包仍是既有的 DSH 系统提示词组装服务；其公开 TypeScript API、Cordis 服务名、事件名、配置字段和磁盘路径均不改变。

系统不为旧的 `@deepseek-ai/dsh-system-prompt` 包名提供兼容别名。workspace 安装只创建 WangH scope 下的包链接，WangH 上游补丁会记录该重命名，使源码同步将其作为一项由部署拥有的修改整体重新应用。

其他 DSH 包保留原有名称。该重命名只标识负责 WangH 模型侧系统指令的包，不会占用无关上游包的所有权，也不会改变提供方协议行为。

## 考虑过的替代方案

**保留上游包名，只修改提示词文本。** 运行时输出会是 WangH 专用内容，但清单、诊断、fixture 和依赖图仍把其所有者标为 DeepSeek。更新和故障分析期间，这种不一致会模糊所有权。

**把所有 DSH 包都重命名到 WangH scope。** 大多数包仍实现与上游身份无关的运行时能力。全仓库重设 scope 会制造不必要的补丁变化，并掩盖究竟哪个组件包含 WangH 拥有的模型身份。

**为旧包名发布别名。** 同一个 Cordis 服务拥有两个包名会造成依赖和组合歧义。WangH 会整体构建这个预发布 workspace，并能原子更新所有使用方，因此当前没有兼容别名的使用者。

## 影响

WangH 在包级别明确拥有模型侧系统指令组装和用户可见身份，而该包的运行时 API 和会话事件格式保持不变。刷新上游 DSH 时必须重新应用已记录的重命名，新增使用方必须依赖 WangH scope 下的名称。仍引用 `@deepseek-ai/dsh-system-prompt` 的外部配置会解析失败，不会收到静默兼容映射。

## 测试

workspace 安装会验证只能解析 WangH scope 下的链接。包测试、GUI 回放、类型检查和生产构建会覆盖重命名后的导入与 Cordis 组合；WangH 上游校验器会检查已记录的 DSH 补丁能否重现源码树。
