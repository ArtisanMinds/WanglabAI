# 2026-11-06 用户记忆（Per-user Memory）审计

## 结论

在 OpenWebUI 控制面（Postgres/SQLite）实现按用户隔离的长期记忆：完成一轮对话后后台抽取一次，下一次 DSH 提示前按相关性召回并注入。没有挂载 graph-memory DSH 插件：该插件每个 DSH_HOME 一个 SQLite、不区分 owner，4 个共享 DSH worker 下会跨用户泄漏，且每个 worker 卷各自一份数据。

## 存储

迁移 `a2b3c4d5e6f7`（down_revision `f1a2b3c4d5e6`，幂等，Postgres + SQLite）新增四张表；上游遗留的 `memory` 表不动。

| 表 | 用途 |
|---|---|
| `user_memory` | 一条记忆：摘要 `content`、`outcome`、SPO `triples`(JSON)、来源问答节选（各 ≤4000 字）、`source_chat_id`、`rating`(-1/0/1)、`recall_count`、`last_recalled_at`。`(user_id, source_turn_id)` 唯一，重放同一轮不重复 |
| `user_memory_turn` | 已完成轮次的抽取队列：状态、尝试次数、退避时间、租约。抽取完成后清空问答原文 |
| `user_memory_recall` | 每次注入了哪些记忆（按 chat、request_id），用于去重、统计和“最近调用”链接 |
| `user_memory_setting` | 用户开关；无记录即关闭 |

每用户最多 500 条，超出时先删最旧的未评“有用”条目。

## 抽取

- 触发：`HarnessExecutor.execute` 在 `done=True` 发出后调用 `schedule_turn_memory`（仅 `dsh_native`、非图像模型、成功完成的轮次）。函数只创建后台 task，不阻塞流。
- 资格：管理员全局开 + 用户开 + 聊天归该用户所有、无 `share_id`、非 `local:`/`shared-` id。处理时再次检查，期间被分享或关闭则跳过。
- 队列：持久行 + 每进程有界 `asyncio.Queue(64)`、2 个 worker。队列满时行保持 pending，由该用户下一轮顺带清扫（每次最多 2 条）。多进程（8 个 Uvicorn worker）靠条件 UPDATE 领取（status/next_attempt_at/lease），同一轮只有一个进程能拿到。
- 每次领取最多 1 次 LLM 调用。供应商/超时错误：保持 pending，退避 300s、600s，3 次后 `failed`，不会形成重试风暴。输出不符合合同：标记 `invalid`，不修补、不重试。
- 合同（移植 graph-memory `contract.ts`/`extract.ts`）：严格 JSON，恰好 `keep, summary, outcome, triples` 四个字段；outcome 枚举；triple 恰好 subject/predicate/object。新增 `keep`，寒暄类不入库。
- “没用”反馈：最近 20 条被评“没用”的摘要放进提示词 `<Not Useful>`；结果与之 token Jaccard ≥0.6 时也不入库。
- 输入只取用户可见文本：剥离记忆块、`@` 引用对话、工作区文件标记，不含推理和工具轨迹。

## 召回

- 钩子：`_handoff_scoped_prompt` 在 `@` 引用展开之后调用 `attach_recalled_memory`，只在 `mode == "queue"` 时召回（steer 不召回）。
- 排序（无向量库）：
  1. 词法：拉丁词 + CJK 二元组，BM25；IDF 覆盖率 <0.34 的不召回，避免“你好/继续”这类问题被最近邻污染。
  2. 图：移植 graph-memory 的导航方法，查询中字面出现的 SPO 词项作种子，LPA 社区缩小候选，PPR 排序，按记忆的最大端点分数映射回记忆。每次调用按该用户的行临时建图，没有跨用户缓存。
  3. 两路按 reciprocal rank 融合（同 `mergeTurnMemoryRanks`）；评“有用”加 0.1；`rating = -1` 完全排除。
- 预算：默认 top-k 5、约 1200 token（CJK 1 字 1 token，其余 4 字符 1 token 估算），超预算先降为只发摘要再丢弃。
- 去重：同一 chat 已注入过的记忆、来源就是当前 chat 的记忆不再注入；浏览器重投同一 requestId 时复用同一组记忆，计数不重复。
- 注入格式：追加一个文本块，复用宿主已有的 `<wangh-referenced-conversation>` 框架，JSON 头为 `{"title":"Recalled memory","kind":"user-memory"}`。DSH 气泡按现有正则隐藏该块；分享链接由 `chat_sharing._REFERENCED_CONVERSATION` 剥离；编辑时 DSH 客户端不回传该块，后端也会先剥离旧记忆块。块内文字中的闭合标签被替换，不能提前闭合框架。块写入 DSH 会话日志，符合 DSH “模型可见 ⇔ 有日志”规则。
- 标题任务：`strip_for_title` 只去掉记忆块，标题不会被召回内容带偏。

## 隔离

- 所有模型方法都以 `user_id` 为条件；没有跨账户列举方法。用户 B 对 A 的记忆 id 调用读/改/评/删一律 404。
- 管理员只能看自己的记忆；`GET /api/v1/memories/admin/users/{id}` 仅在 `ENABLE_ADMIN_CHAT_ACCESS=True` 时可用（生产为 False，返回 403）。
- 删除聊天（`Chats._delete_chat_rows`，覆盖单删、按用户/文件夹批删、清空和撤销分享副本；空草稿过期清理不经过它，但空草稿没有轮次可抽取）：同事务删除该聊天派生的未评/没用记忆、待抽取轮次和召回记录；评“有用”的保留摘要，清空来源节选与链接。删除用户：同事务删除其全部记忆数据。
- 用户关闭记忆：立即删除其 pending/running 轮次（未抽取的对话原文）。已有记忆保留，可列出/删除/清空。
- 列表里来源 chat 不再属于该用户时不显示链接。

## 界面

- 设置 → 个性化（新标签，`SettingsModal.svelte`）：记忆开关（默认关；管理员关闭时禁用并提示）、费用说明与待处理数、手动添加、筛选（全部/有用/没用/未评价）与搜索、每条记忆的内容、来源对话链接、创建时间、调用次数、最近调用（链接到当时的对话）、有用/没用（再次点击取消）、编辑、删除、全部清空（确认框）。
- 管理员：管理 → 模型 → 设置 → 默认值，在“标题生成”下方新增“用户记忆”开关（默认开放、用户自行开启）和“记忆提取模型”（留空则用标题生成模型 TASK_MODEL，再退到可见的 flash/mini 文本模型）。
- 回复中的使用提示：DSH 聊天表面由其他 agent 维护，本次没有在气泡上加标记；“最近调用”链接和 `GET /api/v1/memories/recalls/{chat_id}` 可查看某对话用过哪些记忆。

## 计费与成本

- 抽取通过 `routers.openai.generate_chat_completion` 调用（与标题任务相同的 provider 适配、余额检查和扣费），并按 `_record_title_billing` 的方式在该轮 AgentRun 上记录回执：`provider="new-api:user-memory"`、`wanglab_request_purpose="user-memory"`、幂等键 `user-memory:{new_api_request_id}`，未结算时标记待对账并唤醒对账。
- 成本上限：每个完成轮次最多 3 次抽取调用（通常 1 次），`max_tokens=600`，输入为截断后的问答（各 ≤4000 字）+ ≤3 条前序摘要 + ≤20 条“没用”摘要。召回为纯本地计算，不调用模型。
- 召回注入每轮 ≤ 约 1200 token，并随会话历史留存；同一 chat 不重复注入同一记忆，限制了累积。

## 对他人文件的钩子

| 文件 | 行 | 内容 |
|---|---|---|
| `backend/open_webui/routers/dsh_web.py` | 4967–4970 | 引用展开后调用 `attach_recalled_memory(...)` |
| `backend/open_webui/utils/harness_runtime.py` | 4862, 4869 | 标题任务输入用 `strip_for_title(self.prompt.text)` |
| `backend/open_webui/utils/harness_runtime.py` | 4891–4896 | 完成后 `schedule_turn_memory(...)` |
| `backend/open_webui/models/chats.py` | 2234–2236 | `_delete_chat_rows` 内 `delete_memories_for_chats(db, ids)` |
| `backend/open_webui/models/users.py` | 1106–1108 | `delete_user_by_id` 内 `delete_memories_for_user(db, id)` |
| `backend/open_webui/main.py` | 561–563, 748–750 | 安装配置、注册 `/api/v1/memories` 路由 |
| `src/lib/components/chat/SettingsModal.svelte` | 新 tab | 个性化标签 |
| `src/lib/components/admin/Settings/Models/ModelSettingsModal.svelte` | 加载/保存/渲染 | 记忆配置 |

## 已知限制

- 在已运行轮次中排队转发（queue 直通 DSH）的后续消息不会单独抽取；召回仍会注入。
- 编辑最后一条消息会形成新分支，召回去重按 chat 记录，可能少注入一次本可再用的记忆。
- 聊天搜索索引、对话导出和（开启时的）管理员会话查看会包含记忆块原文；均为同一用户自己的数据，分享链接已剥离。
- 记忆块以“引用对话”框架隐藏；如果 DSH 客户端改动该正则，需要同步 `text.py`。
- 词法召回对同义改写不敏感（没有向量）；图路线只覆盖字面出现的 SPO 词项。

## 验证

- `pytest open_webui/test/unit/test_user_memory.py`：23 passed。
- 相关回归：`test_dsh_prompt_admission / test_conversation_references / test_chat_sharing / test_title_generation / test_file_cleanup / test_harness_native_streaming / test_harness_chat_payload / test_dsh_chat_fork / test_projects`：186 passed、1 failed（`test_recovered_provider_refresh_preserves_live_binding_and_credentials`，单独运行也失败，栈在 `_managed_model_catalog → Models.get_all_models` 缺 `model` 表，与记忆无关）。
- `test_upstream_security_sync / test_folder_ownership / test_shared_folder_files / test_user_memory / test_dsh_history / test_harness_host_events`：167 passed（fakeredis 临时装在 `/tmp/um-deps-min`）。
- `vitest run src/lib/utils/userMemory.test.ts src/lib/i18n/locales/wanghCopy.test.ts`：7 passed。
- `svelte-check` 过滤本次文件：新文件 0 错误 0 警告；`SettingsModal.svelte:44` 的 `show` 类型错误在 HEAD 已存在。
