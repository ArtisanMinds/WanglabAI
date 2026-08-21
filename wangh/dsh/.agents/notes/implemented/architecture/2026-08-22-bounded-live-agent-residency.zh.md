# Agent Note: 限制活体 Agent 驻留且不删除持久 Session

Status: implemented

[English](2026-08-22-bounded-live-agent-residency.md) | 中文

## 问题

一个长期运行的共享 Host 可能服务远多于同时活跃数量的持久对话。如果每个打开过的对话都让 Agent、Session、插件 scope、工具注册表和重建历史驻留到进程关闭，内存用量就会随历史对话总数增长，而不是随活跃工作集增长。按用户启动 Host 进程虽然能限制单进程内的累积，却会复制完整 DSH runtime，在多用户部署规模下成本更高。

Session 持久化已经使非活跃对话可以恢复，`AgentHandle.dispose()` 也已经持有达到完全停稳的销毁能力。缺少的决策是：共享 Host 何时可以使用这项能力，同时不把内存回收误作用户可见的 Session 删除，也不与同一身份的新请求产生竞态。

## 决策

`dsh-host-apiproxy` 保留它创建、恢复或分叉的每个普通 Agent 的 `AgentHandle`。`liveAgentIdleTimeoutMinutes` 控制 Host 持有 Agent 的空闲回收，默认为 `0`，即保留通用 DSH 的无限驻留默认值。`liveAgentReapIntervalSeconds` 控制扫描间隔，默认为 `60`。需要限制驻留集合的部署显式启用超时；WangH 使用十分钟超时和三十秒扫描。

每当 Host 解析返回那个确切 Agent，以及它的状态发生变化时，网关都会更新该 Agent 的最后使用时间。只有同时满足以下条件，扫描才能回收它：存在持久 Session 后端；同一 Agent 仍以该身份注册；状态为 `idle`；inbox 没有待处理消息；没有待回答的用户问题或待处理审批；没有属于它且状态为 `running` 或 `stopping` 的后台任务；空闲时间已经超过阈值。由其他 Host 机制持有的 Agent 不在该表中，网关不会回收它们。

回收会调用并等待 handle 的 disposer。正常 Agent 生命周期会达到完全停稳、flush Session、注销 Agent 与 Session，并拆除 Agent scope。持久工件、Workspace 成员关系、归档状态和 Session 列表元数据都会保留。只有在本次回收持有销毁过程期间，Host 事件流才抑制 `host/session-removed`；因此已连接客户端会保留对话，之后的 `session.list` 也会返回同一个持久身份。

每个身份只有一个回收 Promise。所有通用解析、显式创建／恢复路径和冷解析器都会先等待这个 Promise，再读取活体注册表。因此，请求要么在回收开始前复用旧 Agent，要么在其销毁完全停稳后恢复；不能在旧 scope 仍在拆除时发布替代实例。如果销毁失败且那个确切 Agent 仍然注册，网关会保留其 handle、刷新最后使用时间、记录失败，并允许之后的扫描重试。

冷访问沿用既有持久化解析器。它通过正常恢复路径重建 Session 及其已记录的 preset，保留新 handle，并在同一个不透明 Session 身份下继续。回收不添加持久事件或格式，也不改变模型可见历史。

## 曾考虑的替代方案

**让每个 Agent 驻留到 Worker 重启。** 这能让首次访问后始终保持最低延迟，却会使共享 Worker 的内存随其运行期间打开过的每个对话增长。把 Worker 重启当垃圾回收还会中断无关的活跃对话，并失去共享 runtime 持续热加载的延迟优势。

**每个用户运行一个完整 DSH 进程。** 这会限制每个进程的对话集合，却会为每个活跃用户重复 runtime 代码、提供方目录、插件图和基线内存。轻量用户执行隔离属于执行器层，不要求复制 Host 控制平面。

**Agent 空闲时删除 Session。** 空闲是资源状态，不是用户意图。发送 `host/session-removed` 或删除持久化数据会让一次优化抹掉对话历史，并破坏冷恢复。

**不设置逐身份栅栏就执行销毁。** 新解析器可能在异步拆除期间观察到旧 Agent，或在其 scope 与 Session 分离前发布替代实例。等待一个回收 Promise 可以保持活体身份唯一性保证。

## 后果

共享 Worker 会持续热加载提供方与插件基础设施，同时让驻留 Agent 内存跟随最近活跃的对话。对话在回收后的首次访问要付出既有冷恢复成本，部署通过超时值选择这项取舍。内存回收不会出现在对话列表和持久数据中，真正的 Session 删除仍会发送正常移除事件。

这项策略依赖每一种延后活动都由 inbox、交互注册表或任务注册表表达。新增长的 Host 持有活动如果能在 Agent idle 时继续存活，就必须让 Agent 保持非 idle，或加入回收资格检查。

## 测试

API Remote 测试固定冷恢复前后的回收栅栏与 handle 保留行为。ApiProxy 生命周期测试先用 inbox 工作阻止回收，再验证完全停稳的销毁且不发送 `host/session-removed`。配置测试固定默认禁用行为，以及超时和扫描间隔的校验。待处理交互和活跃任务的资格检查共用同一个扫描谓词，但还没有各自的分支测试。
