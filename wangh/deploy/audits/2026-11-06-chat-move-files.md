# 对话移入文件夹时文件的去向

日期：2026-11-06。状态：已实现，单元测试通过，未部署。

## 1. 旧行为和问题

- 对话放在默认列表时，文件在它自己的私有目录 `.wangh/chats/<sha256(用户:对话)>`。
- 把对话移入文件夹 X 后，文件仍留在私有目录。文件夹的文件页多出一个虚拟目录 `.conversation-files/<对话 id>`，后端用 `WorkspaceFileSource` 把它映射到各成员对话的私有目录，并整体设为只读。
- 用户在文件夹里看得到这些文件，但不能重命名、移到回收站或整理。操作时报 “Private workspace directories cannot be changed”。
- 更早的一套方案（`workspace_imported_root`）是把私有目录复制进文件夹，留下两份。
- 分支：文件夹里的对话分出分支时，分支继承了父对话的 `workspace_private_root`。之后分支移出文件夹，两个对话会写同一个私有目录。

## 2. 新规则

目录分两类：

- 单对话目录：对话的私有目录 `.wangh/chats/<hash>`，只属于一个对话。
- 多对话目录：文件夹根 `.folders/<id>`（或 `meta.workspace_root`）和项目根 `.projects/<id>`，属于文件夹，由其中所有对话共享。

| 操作 | 文件 | 说明 |
|---|---|---|
| 默认 → 文件夹 X | 移动 | 私有目录的每个顶层条目移到 X 根目录并合并；`.attachments/` 的子项直接并入 X 根目录（文件夹上传就在根目录）。`.wangh` 等内部目录不动。 |
| 文件夹 A → 文件夹 B | 不动 | A 的文件属于 A，不随对话走。 |
| 文件夹 → 默认（“移出文件夹”） | 不动 | 对话拿回自己的私有目录（通常是空的，移入时已搬走）。 |
| 分支，源对话在默认列表 | 复制 | 源私有目录复制到分支自己的私有目录（`files/import`，行为未改）。 |
| 分支，源对话在文件夹里 | 不动 | 分支留在同一文件夹，共享文件夹文件；不再继承父对话的私有目录。 |
| 对话正在回复 | 拒绝 | 改变文件夹返回 409 “This conversation is still replying…”。 |

单对话目录只有在确实归这个对话所有时才会被移动（`owned_private_root`）：路径必须在 `.wangh/chats/` 下；如果另一个仍在默认列表的对话也在这个目录里执行（旧分支），或这个目录不是本对话派生出的目录而又被别的会话引用，就不移动。多对话目录从不随对话移动。

### 2.1 重名

重名时给移入的条目改名为 `名字 (2)`、`名字 (3)`……，保留扩展名：`report.pdf` → `report (2).pdf`，`data` → `data (2)`，`.env` → `.env (2)`。文件夹原有文件不改名、不覆盖。并发下执行器返回 409 时换下一个名字重试，最多 20 次。

### 2.2 元数据、配额和失败

- 每移动一个条目，调用 `move_file_locations` 迁移 FileRecord 位置；目标是项目根时同时更新 StorageLedger。
- 移动前先查配额：文件夹剩余空间不够时直接返回 413 “Not enough folder storage to move this conversation's files (X needed, Y available)”，一个文件都不动，对话也不移入文件夹。
- 中途某个条目失败（配额 413/507 或执行器错误）时返回错误，消息里写明已移动几个、共几个；对话的文件夹不变。已移动的条目记入 `workspace_moves`，所以它们的旧链接仍然可用。重试只移动剩下的条目（已移走的不在源目录里了）。
- 每个对话有一个数据库租约 `workspace_files_move_lease`（`SELECT … FOR UPDATE`，15 分钟过期），防止 8 个 Uvicorn worker 同时移动同一个对话。前台移动遇到租约被占时返回 409，稍后重试即可。

## 3. 历史链接

已发布的消息和日志不改写。每次移动在对话的 `AgentSession.context_state.workspace_moves` 里记一条 `{from, to, root}`。打开文件链接、预览、下载时：

- 先按最长前缀把旧路径翻译成新路径，例如 `<私有目录>/report.pdf` → `<文件夹>/report (2).pdf`，子路径同样翻译。
- 对话在文件夹里时，翻译后的路径就是文件夹里的普通文件，可读可写；同一文件夹其他成员的历史里复制过的链接也能打开。
- 对话移出文件夹后，旧链接仍能打开已移走的文件，但只读（写入、重命名返回 409 “Historical workspace files are read-only”），而且只能访问被移走的那个条目，不能借此访问整个文件夹。
- 0.9 之前文件夹对话的历史里可能有 `.folder-files/.conversation-files/<对话 id>/…` 这种虚拟链接，也按移动记录翻译到文件夹里的新位置；找不到移动记录的返回不存在。
- 对话以前用过的文件夹根（`workspace_roots`）仍可只读访问。
- 私有内部目录（`.wangh` 等）任何时候都不可读。

## 4. 已删除的代码

- 后端：常量 `CONVERSATION_FILES_DIRECTORY`、类 `WorkspaceFileSource`、`WorkspaceScope.sources` 和 `resolve_path`、`_resolved_workspace_path`、目录列表里的虚拟条目、归档和回收站里针对 `.conversation-files` 的只读分支、DSH 文件 RPC 里针对 sources 的特判。`WorkspaceScope` 改为只带 `history_roots` 和 `moves`。
- 前端：`WorkspaceStorage.svelte` 里的 `readOnlyDirectory` 和 `.conversation-files` 显示名；i18n 键 “Conversation files are read-only in this folder…”。新增菜单项“移出文件夹 / Remove from folder”（`ChatMenu.svelte`，`ChatItem.svelte` 允许 `folderId` 为 null）。
- 保留：真正的私有目录（`.wangh`、`.wangh-runtime`、`.wangh-trash`、`.dsh`、`.cache`、`.composer`、`__pycache__`）仍受保护。DSH 侧 `file-change-paths.ts` 里的 `.conversation-files` 只用于给旧文件变更记录生成标签，删掉后旧记录的标签会露出对话哈希，所以保留。

## 5. 旧数据迁移

不需要 Alembic，也不需要手动执行。迁移是惰性的、按文件夹进行、可重复执行：

- 触发：列出某个文件夹的文件（`/list` 带文件夹 scope），或打开、执行文件夹里的对话（`_prepare_execution_workspace`）。同一进程里同一文件夹每 60 秒最多启动一次，在后台运行，不阻塞请求。
- 对文件夹里每个尚未标记 `workspace_files_migrated` 的对话：正在回复的跳过；拿不到租约的跳过；用旧复制方案导入过的（`workspace_imported_root` 等于该文件夹根）直接标记完成，不再移动，避免出现第二份；其余按第 2 节规则移动并标记完成。
- 执行器返回 5xx 时本轮停止，下次触发再继续；其他错误只记日志，该对话下次重试。
- 部署后用户什么都不用做。打开文件夹时，残留在私有目录里的文件会逐步出现在文件夹根目录，重名的按 `名字 (2)` 改名。
- 残留：旧复制方案导入过的对话，私有目录里的原件不会删除。它们不再显示在文件夹里，也不再占用文件夹配额。

## 6. 分支前后对比

- 默认列表对话的分支：以前和现在都把源私有目录复制到分支的私有目录。
- 文件夹对话的分支：以前留在同一文件夹，不复制，但继承父对话的私有目录；现在不再继承（`insert_dsh_fork` 删除 `workspace_private_root`），并标记已迁移，同时继承父对话的 `workspace_moves`，父对话历史里的旧链接在分支里也能打开。

## 7. 测试

- 新增 `backend/open_webui/test/unit/test_chat_move_files.py`：重名命名；默认 → 文件夹的合并和元数据迁移；文件夹 → 文件夹和文件夹 → 默认不动文件；回复中返回 409；配额预检；中途失败后重试；租约互斥；历史链接翻译（文件夹内、移出后只读、旧 `.conversation-files` 链接）；文件夹列表没有只读条目；旧数据迁移（只执行一次、等待其他 worker 的租约、跳过回复中的对话、不重复导入过的文件、失败后重试）；后台调度频率；分支不移动父对话目录。
- `test_dsh_chat_fork.py` 新增文件夹分支不继承私有目录的测试。
- 改动的旧测试：`test_shared_folder_files.py`、`test_agent_executor_route.py`、`test_dsh_execution_workspace.py`、`test_dsh_file_attachments.py` 原先断言 `.conversation-files` 虚拟目录和 `WorkspaceFileSource`，这些概念已删除，改为断言 `history_roots`、移动后的历史链接和“列表里没有虚拟目录”。`test/unit/conftest.py` 增加一个自动夹具，单元测试里不启动后台迁移。
